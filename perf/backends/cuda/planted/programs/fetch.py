import urllib.request

import torch

import depot


def main():
    url = depot.start(8111)
    w = torch.randn(1024, 1024, device="cuda")
    total = torch.zeros((), device="cuda")
    for i in range(300):
        raw = urllib.request.urlopen(f"{url}/item/{i}").read()
        x = torch.frombuffer(bytearray(raw), dtype=torch.uint8).to("cuda").float().view(64, 1024)
        total += (x @ w).sum()
    print(float(total))


if __name__ == "__main__":
    main()
