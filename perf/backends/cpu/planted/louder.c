/* Turns a recording up and moves it. Its settings are kept together. */
struct Channel { int *samples, count, gain, offset; };
struct Channel channel;
void louder(int *samples, int count, int gain, int offset) {
  channel = (struct Channel){samples, count, gain, offset};
  for (int i = 0; i < channel.count; i++)
    channel.samples[i] = channel.samples[i] * channel.gain + channel.offset;
}
