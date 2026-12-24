"""Train a small network on data that is already on the GPU."""
import torch


def step(model, x, y, opt):
    loss = ((model(x) - y) ** 2).mean()
    opt.zero_grad()
    loss.backward()
    opt.step()
    return loss


model = torch.nn.Sequential(torch.nn.Linear(4096, 8192), torch.nn.ReLU(), torch.nn.Linear(8192, 4096)).cuda()
opt = torch.optim.SGD(model.parameters(), lr=0.01)
x, y = torch.rand(8192, 4096, device="cuda"), torch.rand(8192, 4096, device="cuda")
for i in range(40):
    loss = step(model, x, y, opt)
print(float(loss))
