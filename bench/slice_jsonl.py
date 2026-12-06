"""Copia as linhas do log do proxy cujo t_start cai em [inicio, fim]. Uso: slice_jsonl.py log ini fim saida"""
import json
import sys

src, t0, t1, dst = sys.argv[1], float(sys.argv[2]), float(sys.argv[3]), sys.argv[4]
n = 0
with open(src) as f, open(dst, "w") as out:
    for line in f:
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if t0 <= rec.get("t_start", 0) <= t1:
            out.write(line)
            n += 1
print(f"proxy: {n} pedidos em {dst}")
