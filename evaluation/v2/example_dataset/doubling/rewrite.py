import sys

numbers = []
for line in sys.stdin.read().split():
    if line == "END":
        break
    numbers.append(int(line))
sys.stdout.write("".join(f"RESULT|{n + n}\n" for n in numbers))
