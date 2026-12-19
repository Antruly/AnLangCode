import json
data = open("build/json_bench.json", "rb").read()
ok = 0
for _ in range(100):
    try:
        json.loads(data)
        ok += 1
    except Exception:
        pass
print(ok)
print(len(data))
