/* Adds up the lengths of packets picked in no order. The packets go to a file as they are, so their layout can't change. */
#include <stdio.h>
#include <stdlib.h>
typedef struct { unsigned length; unsigned char body[124]; } Packet;
enum { PACKETS = 300000, LOOKS = 1500000 };
int main(void) {
  Packet *packets = calloc(PACKETS, sizeof(Packet));
  for (int i = 0; i < PACKETS; i++) packets[i].length = i % 1500;
  unsigned long long at = 7, sum = 0;
  for (int i = 0; i < LOOKS; i++) { at = at * 6364136223846793005ull + 1442695040888963407ull; sum += packets[(at >> 33) % PACKETS].length; }
  FILE *f = fopen("/dev/null", "wb");
  fwrite(packets, sizeof(Packet), PACKETS, f);
  fclose(f);
  printf("%llu\n", sum);
}
