"""Three ways to read a table: down a column of rows, one field of records, and a mask that copies."""
import numpy as np

rows = np.arange(3000 * 2000, dtype=np.float64).reshape(3000, 2000)
people = np.zeros(400_000, dtype=[("age", "f8"), ("name", "S56"), ("zip", "i8"), ("notes", "S56")])
people["age"] = np.arange(400_000) % 90

total = 0.0
for k in range(40):
    total += np.sum(people["age"])
for k in [*range(660)] * 6:
    total += rows[:, k * 3].sum()
kept = 0
for k in range(12):
    kept += len(rows[rows[:, 0] > k * 1000])
print(total, kept)
