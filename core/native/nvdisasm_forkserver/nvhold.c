// nvhold (LD_PRELOAD): one nvdisasm that waits just before it first reads an instruction of its cubin, and answers each
// later cubin that differs from it only in instructions with a fork that goes on from there. See README.md, "A whole
// cubin".
//
// Why a fork prints what nvdisasm prints. nvdisasm reads the whole cubin into one buffer, parses the ELF tables, builds
// its decode tables (90 to 95 % of its time) and only then reads the instructions. This file takes the access rights
// away from the pages that hold .text sections, so the first read of a .text byte stops the process before it happens.
// Until then the process has read only bytes outside .text, and the file's size. A request is served only when its cubin
// has the same size and the same bytes outside .text, so the process is where a plain run on that cubin would be. The
// fork gets the request's .text bytes and goes on as nvdisasm.
//
// What closes the ways round that argument, in this file or in the client:
// - A read of .text that the watch missed. The waiting process never has a real instruction: before nvdisasm's own code
//   runs, every .text byte of the file becomes 0xff, a word that nvdisasm calls illegal on every architecture. So a fork
//   can't list an earlier cubin's instructions. It would refuse the cubin, and the client runs nvdisasm itself.
// - What nvdisasm prints before the stop is in no fork's output, so the client gives such a process up. (Text still in its
//   stdio buffer is fine: a fork inherits it.) So does this file when a write failed, or when a file is open that was not
//   there at the start, because forks would share it.
// - A read that starts before a .text section can reach into it, so a closed range starts 64 bytes early.
// - A page can hold .text and other bytes. The other bytes are read under the trap flag, one instruction at a time, and
//   the page is closed again after each. A string instruction has two memory operands, and both are checked. A trap that
//   didn't come, or a page that didn't close, gives the hold up.
// - nvdisasm reads the file twice and frees the first copy. That copy is closed for good, and so is the page after the
//   second one, so a read of either ends the process. The input FILE has no buffer.
// - nvdisasm may write into its own buffer, so requests are compared with a copy made as the file was read.
// - Behind the file's last byte a plain run has other bytes of its heap than this process. So a file is held only when it
//   ends with one of its own tables and every section with bytes in it lies before that table. A read that runs a little
//   past the end of a section then stays inside the file.
// - A thread, a resized buffer, a second whole-file buffer or a malformed ELF gives the hold up.
// Four things rest on what nvdisasm does, so the client holds only the builds that were compared (hold.py, _HOLD_BUILDS):
// it hands no system call a pointer into a closed page, which would fail with EFAULT instead of stopping; it reads the
// file in no other way than fopen and fread; no instruction of its own gathers from several addresses, of which a fault
// names one; and it follows no offset of a damaged file to a place just behind the file.
//
// The client is rsi_core/nvdisasm/hold.py. It trusts only a fork that exits 0 with an empty stderr, and runs nvdisasm
// itself for everything else.
//
//   NVHOLD=<in>,<request>,<reply>,<turn>,<idle seconds>,<name>    (four descriptors, then two values)
//   in             a file both sides hold (a memfd): the cubin. Its path is nvdisasm's input
//   first reply    "HOLD <stepped reads>\n" | "GAVE UP <why>\n", and the process ends
//   request        "<size>\n" once the cubin is in `in`. A fork prints its listing on stdout and stderr, and then comes
//                  "<exit code or -signal>\n"; or no fork ran: "MISS <why>\n" for a cubin that doesn't fit this process,
//                  "FAILED <why>\n" otherwise
//   turn           a file with the name of the newest process of this kind. One whose name it doesn't hold leaves within
//                  LOOK_MS, so a person has one waiting process however many workers they have
// The process also leaves at the end of the request pipe, and after <idle seconds> without a request.
#define _GNU_SOURCE
#include <dlfcn.h>
#include <elf.h>
#include <errno.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/prctl.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <ucontext.h>
#include <unistd.h>

// glibc's own allocator, under the names it exports for wrappers like these
extern void *__libc_malloc(size_t);
extern void *__libc_calloc(size_t, size_t);
extern void *__libc_realloc(void *, size_t);
extern void *__libc_memalign(size_t, size_t);
extern void __libc_free(void *);

#define PAGE 4096UL
#define REACH 64            // the widest single read: one that starts this far before a range can reach into it
#define MAX_RANGES 4096
#define MAX_STEPS 20000     // stepped reads before giving up: about 0.2 s, near what a hold saves
#define LOOK_MS 100         // how often a waiting process looks at the turn file
#define NAME 16             // the bytes of a process's name in the turn file (and in before_main's sscanf)
#define ILLEGAL 0xff        // every byte of a word that no architecture has
#define TRAP_FLAG 0x100L

struct range { size_t start, end; int section; };

static int in_fd = -1, request_fd, reply_fd, turn_fd, idle_s;
static char name[NAME + 1];
static size_t input_size;
static unsigned long files_before;      // open_files() before main
static FILE *input_file;                // nvdisasm's open input, while it reads it
static int threads;                     // nvdisasm made a thread
static int armed;                       // the watch is on: from the first fopen of the input until the hold

static char *image;                     // the pages of nvdisasm's buffer for the file; they hold nothing else
static size_t image_pages;
static char *buffer;                    // that buffer: `lead` bytes into the image, so never a heap block of its own
static size_t lead;
static char *file_bytes;                // where in the buffer the file starts: nvdisasm keeps 8 bytes before it
static int filled;                      // the image holds the file, and its .text pages are closed
static char *original;                  // the file as it was read
static struct range text[MAX_RANGES];
static int n_text;
static long steps;
static greg_t stepping;                 // the address of the instruction that runs under the trap flag, until its trap
static int faults;                      // how often that instruction faulted again: two operands, each on two pages, at most

static void say(const char *line) {
    size_t n = strlen(line);
    while (n) {
        ssize_t w = write(reply_fd, line, n);
        if (w < 0 && errno == EINTR) continue;
        if (w <= 0) _exit(0);           // nobody reads the answers any more
        line += w;
        n -= w;
    }
}

// The process has no use from here on, because its file holds no instructions: the client runs nvdisasm itself.
static void leave(const char *why) {
    say("GAVE UP ");
    say(why);
    say("\n");
    _exit(0);
}

static void give_up(const char *why) {      // a fork, which goes on as nvdisasm, has nothing to give up
    if (armed) leave(why);
}

static void rights(char *from, size_t size, int prot) {
    if (mprotect(from, size, prot)) give_up("mprotect failed");
}

static void open_image(void) { rights(image, image_pages * PAGE, PROT_READ | PROT_WRITE); }

// ---- the .text sections: the bytes a request may change ----
static int find_text(const char *file, size_t size) {
    const Elf64_Ehdr *eh = (const void *)file;
    if (size < sizeof *eh || memcmp(eh->e_ident, ELFMAG, SELFMAG) || eh->e_ident[EI_CLASS] != ELFCLASS64
        || eh->e_shentsize != sizeof(Elf64_Shdr) || !eh->e_shnum || eh->e_shoff > size || eh->e_shoff % 8
        || eh->e_shnum > (size - eh->e_shoff) / sizeof(Elf64_Shdr) || eh->e_shstrndx >= eh->e_shnum) return 0;
    // The file ends with one of its own tables, and every section with bytes in the file lies before that table, as in
    // every cubin of nvcc. So a read that runs a little past the end of a section still finds bytes of the file, and not
    // those behind it, which a plain run would not have
    size_t last = eh->e_shoff, end = last + eh->e_shnum * sizeof(Elf64_Shdr);
    if (eh->e_phnum && (eh->e_phentsize != sizeof(Elf64_Phdr) || eh->e_phoff > size
                        || eh->e_phnum > (size - eh->e_phoff) / sizeof(Elf64_Phdr))) return 0;
    if (eh->e_phnum && eh->e_phoff > last) {
        last = eh->e_phoff;
        end = last + eh->e_phnum * sizeof(Elf64_Phdr);
    }
    if (end != size) return 0;
    const Elf64_Shdr *sh = (const void *)(file + eh->e_shoff);
    for (int i = 0; i < eh->e_shnum; i++)       // the unused section 0 too: a damaged file may use it
        if (sh[i].sh_type != SHT_NOBITS && sh[i].sh_size
            && (sh[i].sh_offset > last || sh[i].sh_size > last - sh[i].sh_offset)) return 0;
    const Elf64_Shdr *names = &sh[eh->e_shstrndx];
    if (names->sh_type == SHT_NOBITS || names->sh_size < 6) return 0;
    n_text = 0;
    for (int i = 1; i < eh->e_shnum; i++) {
        if (sh[i].sh_type != SHT_PROGBITS || !(sh[i].sh_flags & SHF_EXECINSTR) || !sh[i].sh_size) continue;
        if (n_text == MAX_RANGES || sh[i].sh_name > names->sh_size - 6
            || memcmp(file + names->sh_offset + sh[i].sh_name, ".text.", 6)) return 0;
        text[n_text++] = (struct range){sh[i].sh_offset, sh[i].sh_offset + sh[i].sh_size, i};
    }
    // the section headers and every other section lie outside the ranges: an overlap means a malformed file
    for (int k = 0; k < n_text; k++) {
        if (text[k].start < sizeof *eh) return 0;
        if (text[k].start < eh->e_shoff + eh->e_shnum * sizeof(Elf64_Shdr) && text[k].end > eh->e_shoff) return 0;
        for (int i = 1; i < eh->e_shnum; i++) {
            if (sh[i].sh_type == SHT_NOBITS || !sh[i].sh_size || i == text[k].section) continue;
            if (text[k].start < sh[i].sh_offset + sh[i].sh_size && text[k].end > sh[i].sh_offset) return 0;
        }
    }
    return n_text > 0;
}

// Fill the .text sections of the input file with an illegal word, or say that the file is no cubin to hold.
// `lead` is how far into its first page the buffer should start, so that the first .text section begins a page. The name
// tables lie before .text, and on a shared page each read of them costs two faults: up to 6,180 of them, about 50 ms,
// against at most 109 with this. It only saves time.
static int hide_text(void) {
    char *file = mmap(NULL, input_size, PROT_READ | PROT_WRITE, MAP_SHARED, in_fd, 0);
    if (file == MAP_FAILED) return 0;
    int found = find_text(file, input_size);
    size_t first = input_size;
    for (int k = 0; found && k < n_text; k++) {
        memset(file + text[k].start, ILLEGAL, text[k].end - text[k].start);
        if (text[k].start < first) first = text[k].start;
    }
    munmap(file, input_size);
    lead = (REACH - 8 - first + 15) & (PAGE - 1) & ~15UL;       // the file starts 8 bytes in; malloc aligns to 16
    return found;
}

static void close_text(void) {
    for (int k = 0; k < n_text; k++) {      // a range starts at least 64 bytes into the file, after the ELF header
        uintptr_t from = (uintptr_t)(file_bytes + text[k].start - REACH) & ~(PAGE - 1);
        uintptr_t to = ((uintptr_t)(file_bytes + text[k].end) + PAGE - 1) & ~(PAGE - 1);
        rights((char *)from, to - from, PROT_NONE);
    }
}

static int in_text(const char *at) {
    for (int k = 0; k < n_text; k++)
        if (at + REACH >= file_bytes + text[k].start && at < file_bytes + text[k].end) return 1;
    return 0;
}

// movs and cmps have two memory operands, at rsi and rdi, and a fault names only one. The trap flag stops after each round
// of a repeated one, so both addresses of the round to come are looked at.
static int string_reaches_text(const greg_t *regs) {
    const unsigned char *ip = (void *)regs[REG_RIP];
    while (*ip == 0xf2 || *ip == 0xf3 || *ip == 0x66 || *ip == 0x67 || (*ip & 0xf0) == 0x40) ip++;      // prefixes
    return *ip >= 0xa4 && *ip <= 0xa7 && (in_text((char *)regs[REG_RSI]) || in_text((char *)regs[REG_RDI]));
}

// ---- the hold ----
static int same_outside_text(const char *other) {
    for (size_t at = 0; at < input_size;) {     // from one range to the next, which need no order
        size_t start = input_size, end = input_size;
        for (int k = 0; k < n_text; k++)
            if (text[k].end > at && text[k].start < start) { start = text[k].start; end = text[k].end; }
        if (start > at && memcmp(original + at, other + at, start - at)) return 0;
        at = end;
    }
    return 1;
}

static int my_turn(void) {
    char now[NAME];
    return pread(turn_fd, now, NAME, 0) == NAME && !memcmp(now, name, NAME);
}

// The size a request names, or -1 once this process should leave.
static long next_request(void) {
    char line[24];
    size_t n = 0;
    for (long waited = 0; waited < idle_s * 1000L;) {
        struct pollfd p = {.fd = request_fd, .events = POLLIN};
        int r = poll(&p, 1, LOOK_MS);
        if (r < 0 && errno != EINTR) return -1;
        if (r <= 0) {
            if (!my_turn()) return -1;
            waited += LOOK_MS;
            continue;
        }
        if (read(request_fd, line + n, 1) != 1) return -1;
        if (line[n] == '\n') { line[n] = 0; return atol(line); }
        if (++n == sizeof line) return -1;
    }
    return -1;
}

// Why `other` can't be filled with the request's cubin and served, or NULL.
static const char *load(char *other, long size) {
    struct stat st;
    if (fstat(in_fd, &st) || st.st_size != size || (size_t)size != input_size) return "MISS size\n";
    for (size_t got = 0; got < input_size;) {
        ssize_t r = pread(in_fd, other + got, input_size - got, got);
        if (r < 0 && errno == EINTR) continue;
        if (r <= 0) return "FAILED read\n";
        got += r;
    }
    return same_outside_text(other) ? NULL : "MISS bytes outside .text\n";
}

// A number that changes when a file is opened, closed or replaced.
static unsigned long open_files(void) {
    unsigned long mix = 0;
    struct stat st;
    for (int fd = 0; fd < 1024; fd++)
        if (!fstat(fd, &st)) mix = (((mix + fd) * 1000003 + st.st_dev) * 1000003 + st.st_ino) * 1000003;
    return mix;
}

// Answer requests. Returns only in a fork, which goes on as nvdisasm on the request's cubin.
static void hold(void) {
    char line[48];
    if (open_files() != files_before) give_up("a file is open that forks would share");
    if (ferror_unlocked(stdout) || ferror_unlocked(stderr)) give_up("a write failed");
    char *other = mmap(NULL, input_size, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (other == MAP_FAILED) give_up("no memory");
    open_image();
    armed = 0;
    snprintf(line, sizeof line, "HOLD %ld\n", steps);
    say(line);
    for (long size; (size = next_request()) >= 0;) {
        const char *unfit = load(other, size);
        if (unfit) { say(unfit); continue; }
        pid_t holder = getpid(), child = fork();
        if (child < 0) { say("FAILED fork\n"); continue; }
        if (child == 0) {
            if (prctl(PR_SET_PDEATHSIG, SIGKILL) || getppid() != holder) _exit(120);
            in_fd = -1;                         // the file stays open: nvdisasm may not have opened it for the last time
            close(request_fd);
            close(reply_fd);
            close(turn_fd);
            for (int k = 0; k < n_text; k++)    // .text alone: nvdisasm has written no byte of it yet either
                memcpy(file_bytes + text[k].start, other + text[k].start, text[k].end - text[k].start);
            munmap(other, input_size);
            signal(SIGSEGV, SIG_DFL);
            signal(SIGTRAP, SIG_DFL);
            return;
        }
        int status = 0;
        pid_t w;
        do w = waitpid(child, &status, 0); while (w < 0 && errno == EINTR);
        if (w < 0) _exit(0);
        snprintf(line, sizeof line, "%d\n", WIFEXITED(status) ? WEXITSTATUS(status) : -WTERMSIG(status));
        say(line);
    }
    _exit(0);
}

static void on_segv(int sig, siginfo_t *info, void *context) {
    greg_t *regs = ((ucontext_t *)context)->uc_mcontext.gregs;
    char *at = info->si_addr;
    int saved = errno;
    if (!armed || !filled || at < image || at >= image + image_pages * PAGE) { signal(sig, SIG_DFL); return; }
    // a stepped read may fault again, on its next page or operand, and then its trap flag is still set. Any other fault
    // means that a trap never came and a page stayed open
    if (stepping && (stepping != regs[REG_RIP] || !(regs[REG_EFL] & TRAP_FLAG) || ++faults > 3))
        give_up("a stepped read had no trap");
    regs[REG_EFL] &= ~TRAP_FLAG;
    if (in_text(at) || string_reaches_text(regs)) { hold(); errno = saved; return; }
    if (++steps > MAX_STEPS) give_up("too many stepped reads");
    rights((char *)((uintptr_t)at & ~(PAGE - 1)), PAGE, PROT_READ | PROT_WRITE);
    stepping = regs[REG_RIP];
    regs[REG_EFL] |= TRAP_FLAG;
}

static void on_trap(int sig, siginfo_t *info, void *context) {
    (void)sig;
    (void)info;
    ((ucontext_t *)context)->uc_mcontext.gregs[REG_EFL] &= ~TRAP_FLAG;
    stepping = faults = 0;
    if (armed && filled) close_text();
}

// ---- the watch ----
// A program that runs before nvdisasm (the tool sandbox's launcher, the shell that sets the memory limit) loads this file
// too. It hides .text just as well, never opens the input, and is left as it is.
__attribute__((constructor)) static void before_main(void) {
    const char *s = getenv("NVHOLD");
    struct stat st;
    if (!s || sscanf(s, "%d,%d,%d,%d,%d,%16[0-9a-f]", &in_fd, &request_fd, &reply_fd, &turn_fd, &idle_s, name) != 6
        || strlen(name) != NAME || fstat(in_fd, &st)) { in_fd = -1; return; }
    input_size = st.st_size;
    files_before = open_files();
    if (!hide_text()) leave("no .text section, or a malformed file");
}

// The watch begins at the first fopen of the input.
static void begin(void) {
    static char stack[1 << 18];
    stack_t alt = {.ss_sp = stack, .ss_size = sizeof stack};
    struct sigaction segv = {.sa_sigaction = on_segv, .sa_flags = SA_SIGINFO | SA_ONSTACK | SA_NODEFER};
    struct sigaction trap = {.sa_sigaction = on_trap, .sa_flags = SA_SIGINFO | SA_ONSTACK};
    armed = 1;
    if (threads) give_up("a thread");
    if (sigaltstack(&alt, NULL) || sigaction(SIGSEGV, &segv, NULL) || sigaction(SIGTRAP, &trap, NULL)) give_up("no signals");
}

static int is_input(FILE *f) {
    struct stat a, b;
    if (in_fd < 0 || fstat(fileno(f), &a) || fstat(in_fd, &b)) return 0;
    return a.st_dev == b.st_dev && a.st_ino == b.st_ino && (size_t)a.st_size == input_size;
}

FILE *fopen(const char *path, const char *mode) {
    static FILE *(*real)(const char *, const char *);
    if (!real) real = dlsym(RTLD_NEXT, "fopen");
    FILE *f = real(path, mode);
    if (!f || !is_input(f)) return f;
    if (!armed) begin();
    setvbuf(f, NULL, _IONBF, 0);            // no copy of the bytes in a FILE's buffer
    input_file = f;
    return f;
}

size_t fread(void *p, size_t size, size_t n, FILE *f) {
    static size_t (*real)(void *, size_t, size_t, FILE *);
    if (!real) real = dlsym(RTLD_NEXT, "fread");
    if (!armed || f != input_file) return real(p, size, n, f);
    if (!image || (char *)p < image || (char *)p + input_size > image + image_pages * PAGE || size * n < input_size || ftell(f))
        give_up("the file was not read whole into its own buffer");
    if (filled) open_image();
    size_t got = real(p, size, n, f);
    if (got * size != input_size) give_up("the file was not read whole");
    file_bytes = p;
    if (!original) original = mmap(NULL, input_size, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (original == MAP_FAILED) give_up("no memory");
    memcpy(original, file_bytes, input_size);
    filled = 1;
    close_text();
    return got;
}

int fclose(FILE *f) {
    static int (*real)(FILE *);
    if (!real) real = dlsym(RTLD_NEXT, "fclose");
    if (f == input_file) input_file = NULL;
    return real(f);
}

int pthread_create(pthread_t *t, const pthread_attr_t *a, void *(*fn)(void *), void *arg) {
    static int (*real)(pthread_t *, const pthread_attr_t *, void *(*)(void *), void *);
    if (!real) real = dlsym(RTLD_NEXT, "pthread_create");
    threads = 1;
    give_up("a thread");
    return real(t, a, fn, arg);
}

// ---- the heap: nvdisasm's buffer for the file gets pages of its own, and a closed page behind them ----
static void *own_pages(size_t n) {
    if (image) give_up("a second whole-file buffer");
    image_pages = (lead + n + PAGE - 1) / PAGE;
    image = __libc_memalign(PAGE, (image_pages + 1) * PAGE);
    if (!image) give_up("no memory");
    rights(image + image_pages * PAGE, PAGE, PROT_NONE);
    filled = 0;
    buffer = image + lead;
    return buffer;
}

void *malloc(size_t n) {
    // nvdisasm opens the file, allocates, reads and closes, so a table of the same size made later is not the buffer
    return armed && input_file && n >= input_size && n <= input_size + 64 ? own_pages(n) : __libc_malloc(n);
}

void *calloc(size_t k, size_t n) { return __libc_calloc(k, n); }

void free(void *p) {
    if (!p || p != buffer) { __libc_free(p); return; }
    if (!armed) return;                     // the image is never given back to the heap
    rights(image, image_pages * PAGE, PROT_NONE);       // the first copy: whoever still reads it ends the process
    image = buffer = NULL;
    filled = 0;
}

void *realloc(void *p, size_t n) {
    if (!p || p != buffer) return __libc_realloc(p, n);
    give_up("the buffer was resized");
    _exit(120);                             // in a fork, where the buffer is no heap block of its own: a refusal
}
