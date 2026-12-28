"""Coverage-guided Atheris + standalone mutation fuzzer for SQL AST guard."""

from __future__ import annotations

import argparse
import os
import random
import sys

from src.sql_agent.ast_guard import ASTGuard

GUARD = ASTGuard(dialect="duckdb")

SEEDS = [
    b"SELECT order_id FROM fct_orders WHERE created_at >= '2026-01-01' LIMIT 10",
    b"SELECT 1; DROP TABLE users;",
    b"SELECT email FROM raw_customers_cdc WHERE valid_from > '2026-01-01'",
    b"SELECT pg_sleep(10)",
    b"INSERT INTO fct_orders VALUES (1, 2)",
    b"",
    b"SELECT ((((((((((1)))))))))) FROM t",
]


def test_one_input(data: bytes) -> None:
    sql = data.decode("utf-8", errors="ignore")
    result = GUARD.validate(sql)
    assert isinstance(result.is_valid, bool)


def run_smoke(iterations: int) -> None:
    rng = random.Random(20261228)
    for seed in SEEDS:
        test_one_input(seed)
    for _ in range(iterations):
        base = bytearray(rng.choice(SEEDS))
        if base:
            idx = rng.randrange(len(base))
            base[idx] = rng.randrange(256)
        test_one_input(bytes(base))
        test_one_input(os.urandom(rng.randint(0, 256)))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--iterations", type=int, default=0)
    args, rest = parser.parse_known_args()
    if args.iterations > 0:
        run_smoke(args.iterations)
        return
    import atheris

    atheris.instrument_all()
    atheris.Setup([sys.argv[0], *rest], test_one_input)
    atheris.Fuzz()


if __name__ == "__main__":
    main()
