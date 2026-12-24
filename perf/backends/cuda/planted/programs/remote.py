import urllib.request

import torch
from torch.utils.data import DataLoader, Dataset

import depot


class Remote(Dataset):
    def __init__(self, url):
        self.url = url

    def __len__(self):
        return 320

    def __getitem__(self, i):
        raw = urllib.request.urlopen(f"{self.url}/tile/{i}").read()
        return torch.frombuffer(bytearray(raw), dtype=torch.uint8).float()


def main():
    url = depot.start(8112)
    w = torch.randn(1024, 1024, device="cuda")
    for x in DataLoader(Remote(url), batch_size=4, num_workers=1):
        y = x.to("cuda").view(-1, 1024) @ w
    print(float(y.sum()))


if __name__ == "__main__":
    main()
