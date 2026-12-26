import sys

for line in sys.stdin:
    line = line.strip()
    if line == "END":
        break
    print(f"RESULT|{int(line) * 2}")
