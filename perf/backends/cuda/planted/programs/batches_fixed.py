import time

import torch
from torch.utils.data import DataLoader, Dataset


class Clips(Dataset):
    def __len__(self):
        return 40

    def __getitem__(self, i):
        x = torch.arange(200_000, dtype=torch.float32)
        end = time.perf_counter() + 0.02
        while time.perf_counter() < end:
            x = x.sin()
        return x


def main():
    w = torch.randn(1000, 1000, device="cuda")
    for x in DataLoader(Clips(), batch_size=1, num_workers=1):
        y = x.to("cuda").view(200, 1000) @ w
    print(float(y.sum()))


if __name__ == "__main__":
    main()
