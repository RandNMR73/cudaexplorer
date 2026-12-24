import threading
import urllib.request

import torch

import depot


def report(url, done):
    while not done.is_set():
        urllib.request.urlopen(f"{url}/metrics", data=b"step").read()


def main():
    url = depot.start(8113)
    done = threading.Event()
    threading.Thread(target=report, args=(url, done), daemon=True).start()
    field = torch.randn(8192, 8192, device="cuda")
    for _ in range(120):
        field = torch.tanh(field)
        kept = field.cpu()
        field = kept.to("cuda")
    done.set()
    print(float(field.sum()))


if __name__ == "__main__":
    main()
