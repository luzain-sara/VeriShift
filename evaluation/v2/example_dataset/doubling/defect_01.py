import sys

for line in sys.stdin:
    line = line.strip()
    if line == "END":
        break
    number = int(line)
    print(f"RESULT|{number * 2 if number < 100 else number}")
