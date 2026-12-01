#!/usr/bin/env python3
"""Genera el dataset de benchmark (solo stdlib, determinista)."""
import csv
import random
import os

def gen(outdir="data", n_users=50_000, n_orders=200_000, seed=42):
    os.makedirs(outdir, exist_ok=True)
    rnd = random.Random(seed)
    cities = ["Madrid", "Barcelona", "Valencia", "Sevilla", "Bilbao", "Zaragoza"]
    with open(f"{outdir}/users.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "name", "age", "city"])
        for i in range(1, n_users + 1):
            w.writerow([i, f"user_{i}", rnd.randint(18, 80), rnd.choice(cities)])
    with open(f"{outdir}/orders.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "user_id", "amount", "status"])
        for i in range(1, n_orders + 1):
            w.writerow([i, rnd.randint(1, n_users),
                        round(rnd.uniform(5, 500), 2),
                        rnd.choice(["paid", "paid", "paid", "pending", "cancelled"])])
    print(f"generado: {outdir}/users.csv ({n_users}) + {outdir}/orders.csv ({n_orders})")

if __name__ == "__main__":
    import sys
    n_users = int(sys.argv[1]) if len(sys.argv) > 1 else 50_000
    n_orders = int(sys.argv[2]) if len(sys.argv) > 2 else 200_000
    gen(n_users=n_users, n_orders=n_orders)
