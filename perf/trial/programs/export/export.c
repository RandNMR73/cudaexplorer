// Sorts a set of measurements and writes them out as text: ./export [SEED]
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

enum { ROWS = 400000 };

struct row {
    uint32_t key;
    int32_t value;
};

static struct row rows[ROWS];

static int by_key(const void *a, const void *b) {
    const struct row *x = a, *y = b;
    if (x->key != y->key)
        return x->key < y->key ? -1 : 1;
    return (x->value > y->value) - (x->value < y->value);
}

static int digits(char *out, int64_t v) {
    char tmp[24];
    int n = 0, sign = v < 0;
    if (sign)
        v = -v;
    do
        tmp[n++] = (char)('0' + v % 10);
    while (v /= 10);
    if (sign)
        tmp[n++] = '-';
    for (int i = 0; i < n; i++)
        out[i] = tmp[n - 1 - i];
    return n;
}

static void emit(const char *text, size_t n) {
    while (n) {
        ssize_t done = write(STDOUT_FILENO, text, n);
        if (done < 0)
            exit(1);
        text += done;
        n -= (size_t)done;
    }
}

int main(int argc, char **argv) {
    uint32_t s = 88172645u + (argc > 1 ? (uint32_t)atoi(argv[1]) : 1);
    for (int i = 0; i < ROWS; i++) {
        s ^= s << 13, s ^= s >> 17, s ^= s << 5;
        rows[i].key = s % 1000000;
        rows[i].value = (int32_t)(s >> 7) - (1 << 24);
    }
    qsort(rows, ROWS, sizeof rows[0], by_key);
    char line[64];
    for (int i = 0; i < ROWS; i++) {
        int n = digits(line, rows[i].key);
        line[n++] = '\t';
        n += digits(line + n, rows[i].value);
        line[n++] = '\n';
        emit(line, (size_t)n);
    }
    return 0;
}
