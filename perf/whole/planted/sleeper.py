"""Asks whether a job is done, with a fixed pause between the questions."""
import time

done = 0
while done < 30:
    done += 1
    time.sleep(0.03)
print(done)
