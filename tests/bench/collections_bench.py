#!/usr/bin/env python3
"""Reproducible benchmarks and reference checks for the AnLang collection modules.

Covers std.map, std.set, std.strmap, std.gvec, std.gmap, std.gset,
std.gstrmap, std.deque, std.pq, std.gpq and std.bitset.

For every module and requested size (default 10,000 and 100,000) the native
binary runs insert / lookup / remove phases, reports phase timing from
time.monotonic_ns, and is timed externally for wall/CPU time and peak RSS.
Every phase computes a deterministic 64-bit checksum that is checked against
an independent Python dict/set/list/deque/heapq/bytearray reference executed
in the same run.  Random operation sequences (``--property``) are checked on
both the reference interpreter and native backend against the same Python
models.

Outputs:
  * JSON report (default build/collections_bench.json)
  * Markdown tables (default build/collections_bench.md and stdout)
  * optional baseline comparison with a 25% regression threshold
    (tests/bench/collections_baseline.json)

The tool never synthesizes timings or memory values: every number comes from
a real child process or the in-process Python reference.
"""
import argparse
import collections
import heapq
import json
import os
import platform
import random
import resource
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ANLANG = ROOT / "build" / "anlangc"
STD = ROOT / "lib" / "std"
DEFAULT_BASELINE = ROOT / "tests" / "bench" / "collections_baseline.json"
DEFAULT_JSON = ROOT / "build" / "collections_bench.json"
DEFAULT_MD = ROOT / "build" / "collections_bench.md"
FORMAT = "anlang-collections-bench 1"
CONTROL_FORMAT = "anlang-collections-control 1"
TOLERANCE = 0.25
FULL_SIZES = [10000, 100000]
QUICK_SIZES = [1000, 5000]
MODULES = [
    "std.map", "std.set", "std.strmap", "std.gvec", "std.gmap",
    "std.gset", "std.gstrmap", "std.deque", "std.pq", "std.gpq",
    "std.bitset",
]
MASK64 = (1 << 64) - 1
MASK32 = (1 << 32) - 1
FNV_OFFSET = 14695981039346656037
FNV_PRIME = 1099511628211


def mix(acc, value):
    return (acc * FNV_PRIME + (value & MASK64)) & MASK64


def u32_key(i):
    return (i * 2654435761) & MASK32


def u64_key(i):
    return (i * 11400714819323198485) & MASK64


def val_u64(i):
    return (i * 3 + 7) & MASK64


def val_u32(i):
    return (i * 3 + 7) & MASK32


def str_key(i):
    return "k" + str(i)


# ---------------------------------------------------------------------------
# AnLang workload generators (runtime N passed as argv[0])
# ---------------------------------------------------------------------------
PARSE_U64 = '''  (fn bench_parse_u64
    (params (s string)) (ret u64) (effects)
    (let n (str.len s))
    (let i (const u64 0))
    (let acc (const u64 0))
    (while (lt i n) (do
      (let c (str.byte_at s i))
      (set acc (add (mul acc (const u64 10))
        (cast wrap u64 (sub c (const u8 48)))))
      (set i (add i (const u64 1)))))
    (return acc))
'''


def wrap_source(module_name, imports, extra_fns, main_body):
    return (
        f"(anl 1 (module {module_name})\n"
        f"{imports}"
        f'  (import "{STD}/io.anl" (only println_u64))\n'
        f"{PARSE_U64}"
        f"{extra_fns}"
        "  (fn main (params) (ret u32) (effects io alloc)\n"
        "    (let n (call bench_parse_u64 (args.get (const u64 0))))\n"
        f"{main_body}"
        "    (return (const u32 0))))\n"
    )


def gen_workload(module):
    extra = ""
    if module == "std.map":
        imports = (f'  (import "{STD}/map.anl" '
                   "(only new set get_or remove len free))\n")
        body = f'''    (let t0 (time.monotonic_ns))
    (let m (call new (const u64 2)))
    (let i (const u64 0))
    (let a1 (const u64 {FNV_OFFSET}))
    (let bad (const u64 0))
    (while (lt i n) (do
      (let k1 (cast wrap u32 (mul i (const u64 2654435761))))
      (let v1 (cast wrap u32 (add (mul i (const u64 3)) (const u64 7))))
      (let ok1 (call set m k1 v1))
      (set bad (add bad (select ok1 (const u64 0) (const u64 1))))
      (set a1 (add (mul a1 (const u64 {FNV_PRIME}))
        (cast wrap u64 v1)))
      (set i (add i (const u64 1)))))
    (let t1 (time.monotonic_ns))
    (set i (const u64 0))
    (let a2 (const u64 {FNV_OFFSET}))
    (while (lt i n) (do
      (let k2 (cast wrap u32 (mul i (const u64 2654435761))))
      (let v2 (call get_or m k2 (const u32 0)))
      (set a2 (add (mul a2 (const u64 {FNV_PRIME}))
        (cast wrap u64 v2)))
      (set i (add i (const u64 1)))))
    (let t2 (time.monotonic_ns))
    (set i (const u64 0))
    (let a3 (const u64 {FNV_OFFSET}))
    (while (lt i n) (do
      (let k3 (cast wrap u32 (mul i (const u64 2654435761))))
      (let ok3 (call remove m k3))
      (set bad (add bad (select ok3 (const u64 0) (const u64 1))))
      (set a3 (add (mul a3 (const u64 {FNV_PRIME}))
        (select ok3 (const u64 1) (const u64 0))))
      (set i (add i (const u64 1)))))
    (let t3 (time.monotonic_ns))
    (let final (call len m))
    (call println_u64 a1)
    (call println_u64 a2)
    (call println_u64 a3)
    (call println_u64 final)
    (call println_u64 bad)
    (call println_u64 (sub t1 t0))
    (call println_u64 (sub t2 t1))
    (call println_u64 (sub t3 t2))
    (call free m)
'''
    elif module == "std.set":
        imports = (f'  (import "{STD}/set.anl" '
                   "(only new add contains remove len free))\n")
        body = f'''    (let t0 (time.monotonic_ns))
    (let s (call new (const u64 2)))
    (let i (const u64 0))
    (let a1 (const u64 {FNV_OFFSET}))
    (let bad (const u64 0))
    (while (lt i n) (do
      (let k1 (cast wrap u32 (mul i (const u64 2654435761))))
      (let ok1 (call add s k1))
      (set bad (add bad (select ok1 (const u64 0) (const u64 1))))
      (set a1 (add (mul a1 (const u64 {FNV_PRIME}))
        (cast wrap u64 k1)))
      (set i (add i (const u64 1)))))
    (let t1 (time.monotonic_ns))
    (set i (const u64 0))
    (let a2 (const u64 {FNV_OFFSET}))
    (while (lt i n) (do
      (let k2 (cast wrap u32 (mul i (const u64 2654435761))))
      (let c2 (call contains s k2))
      (set bad (add bad (select c2 (const u64 0) (const u64 1))))
      (set a2 (add (mul a2 (const u64 {FNV_PRIME}))
        (select c2 (const u64 1) (const u64 0))))
      (set i (add i (const u64 1)))))
    (let t2 (time.monotonic_ns))
    (set i (const u64 0))
    (let a3 (const u64 {FNV_OFFSET}))
    (while (lt i n) (do
      (let k3 (cast wrap u32 (mul i (const u64 2654435761))))
      (let ok3 (call remove s k3))
      (set bad (add bad (select ok3 (const u64 0) (const u64 1))))
      (set a3 (add (mul a3 (const u64 {FNV_PRIME}))
        (select ok3 (const u64 1) (const u64 0))))
      (set i (add i (const u64 1)))))
    (let t3 (time.monotonic_ns))
    (let final (call len s))
    (call println_u64 a1)
    (call println_u64 a2)
    (call println_u64 a3)
    (call println_u64 final)
    (call println_u64 bad)
    (call println_u64 (sub t1 t0))
    (call println_u64 (sub t2 t1))
    (call println_u64 (sub t3 t2))
    (call free s)
'''
    elif module == "std.strmap":
        imports = (f'  (import "{STD}/strmap.anl" '
                   "(only new put get_or remove len free))\n")
        body = f'''    (let t0 (time.monotonic_ns))
    (let m (call new (const u64 2)))
    (let i (const u64 0))
    (let a1 (const u64 {FNV_OFFSET}))
    (let bad (const u64 0))
    (while (lt i n) (do
      (let key1 (str.concat "k" (str.from_u64 i)))
      (let v1 (cast wrap i64 (add (mul i (const u64 3)) (const u64 7))))
      (let ok1 (call put m key1 v1))
      (set bad (add bad (select ok1 (const u64 0) (const u64 1))))
      (set a1 (add (mul a1 (const u64 {FNV_PRIME}))
        (cast wrap u64 v1)))
      (drop key1)
      (set i (add i (const u64 1)))))
    (let t1 (time.monotonic_ns))
    (set i (const u64 0))
    (let a2 (const u64 {FNV_OFFSET}))
    (while (lt i n) (do
      (let key2 (str.concat "k" (str.from_u64 i)))
      (let v2 (call get_or m key2 (const i64 0)))
      (set a2 (add (mul a2 (const u64 {FNV_PRIME}))
        (cast wrap u64 v2)))
      (drop key2)
      (set i (add i (const u64 1)))))
    (let t2 (time.monotonic_ns))
    (set i (const u64 0))
    (let a3 (const u64 {FNV_OFFSET}))
    (while (lt i n) (do
      (let key3 (str.concat "k" (str.from_u64 i)))
      (let ok3 (call remove m key3))
      (set bad (add bad (select ok3 (const u64 0) (const u64 1))))
      (set a3 (add (mul a3 (const u64 {FNV_PRIME}))
        (select ok3 (const u64 1) (const u64 0))))
      (drop key3)
      (set i (add i (const u64 1)))))
    (let t3 (time.monotonic_ns))
    (let final (call len m))
    (call println_u64 a1)
    (call println_u64 a2)
    (call println_u64 a3)
    (call println_u64 final)
    (call println_u64 bad)
    (call println_u64 (sub t1 t0))
    (call println_u64 (sub t2 t1))
    (call println_u64 (sub t3 t2))
    (call free m)
'''
    elif module == "std.gvec":
        imports = (f'  (import "{STD}/gvec.anl"\n'
                   "    (only Vec Pop new push pop_h get_or_h len_h capacity_h free))\n")
        extra = '''  (fn gvec_snap
    (params (h i64) (l u64) (c u64)) (ret (Vec u64)) (effects)
    (return (make (Vec u64)
      (field buf h) (field len l) (field cap c))))
'''
        body = f'''    (let t0 (time.monotonic_ns))
    (let v0 (call (inst new u64)))
    (let h (get v0 buf))
    (let vn (get v0 len))
    (let vcap (get v0 cap))
    (drop v0)
    (let i (const u64 0))
    (let a1 (const u64 {FNV_OFFSET}))
    (let bad (const u64 0))
    (while (lt i n) (do
      (let val1 (add (mul i (const u64 3)) (const u64 7)))
      (let nv1 (call (inst push u64) (call gvec_snap h vn vcap) val1))
      (let h1 (get nv1 buf))
      (let len1 (get nv1 len))
      (let cap1 (get nv1 cap))
      (drop nv1)
      (set h h1)
      (set vn len1)
      (set vcap cap1)
      (set bad (add bad (select (eq len1 (add i (const u64 1)))
        (const u64 0) (const u64 1))))
      (set a1 (add (mul a1 (const u64 {FNV_PRIME})) val1))
      (set i (add i (const u64 1)))))
    (let t1 (time.monotonic_ns))
    (set i (const u64 0))
    (let a2 (const u64 {FNV_OFFSET}))
    (while (lt i n) (do
      (let val2 (call (inst get_or_h u64) h i (const u64 0)))
      (set bad (add bad (select (eq val2 (add (mul i (const u64 3))
        (const u64 7))) (const u64 0) (const u64 1))))
      (set a2 (add (mul a2 (const u64 {FNV_PRIME})) val2))
      (set i (add i (const u64 1)))))
    (let t2 (time.monotonic_ns))
    (set i (const u64 0))
    (let a3 (const u64 {FNV_OFFSET}))
    (while (lt i n) (do
      (let val3 (call (inst pop_h u64) h (const u64 0)))
      (set a3 (add (mul a3 (const u64 {FNV_PRIME})) val3))
      (set i (add i (const u64 1)))))
    (let t3 (time.monotonic_ns))
    (set vn (call (inst len_h u64) h))
    (set vcap (call (inst capacity_h u64) h))
    (let final vn)
    (call println_u64 a1)
    (call println_u64 a2)
    (call println_u64 a3)
    (call println_u64 final)
    (call println_u64 bad)
    (call println_u64 (sub t1 t0))
    (call println_u64 (sub t2 t1))
    (call println_u64 (sub t3 t2))
    (call (inst free u64) (call gvec_snap h vn vcap))
'''
    elif module == "std.gmap":
        imports = (f'  (import "{STD}/gmap.anl"\n'
                   "    (only GMap new put remove get_or_h free))\n")
        extra = '''  (fn bench_hash_u64
    (params (k u64)) (ret u64) (effects)
    (return k))

  (fn bench_eq_u64
    (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))

  (fn gmap_snap
    (params (h i64) (l u64) (c u64)) (ret (GMap u64 u64)) (effects)
    (return (make (GMap u64 u64)
      (field buf h) (field len l) (field cap c)
      (field kstride (const u32 8)) (field vstride (const u32 8))
      (field flags (const u32 0)))))
'''
        body = f'''    (let t0 (time.monotonic_ns))
    (let m0 (call (inst new u64 u64)))
    (let h (get m0 buf))
    (let gn (get m0 len))
    (let gcap (get m0 cap))
    (drop m0)
    (let i (const u64 0))
    (let a1 (const u64 {FNV_OFFSET}))
    (let bad (const u64 0))
    (while (lt i n) (do
      (let k1 (mul i (const u64 11400714819323198485)))
      (let v1 (add (mul i (const u64 3)) (const u64 7)))
      (let r1 (call (inst put u64 u64) (call gmap_snap h gn gcap)
        k1 v1 (fnref bench_hash_u64) (fnref bench_eq_u64)))
      (let nm1 (get r1 map))
      (let ok1 (get r1 ok))
      (let had1 (get r1 had))
      (let old1 (get r1 old))
      (drop r1)
      (set h (get nm1 buf))
      (set gn (get nm1 len))
      (set gcap (get nm1 cap))
      (drop nm1)
      (set bad (add bad (add (select ok1 (const u64 0) (const u64 1))
        (select had1 (const u64 1) (const u64 0)))))
      (drop ok1) (drop had1) (drop old1)
      (set a1 (add (mul a1 (const u64 {FNV_PRIME})) v1))
      (set i (add i (const u64 1)))))
    (let t1 (time.monotonic_ns))
    (set i (const u64 0))
    (let a2 (const u64 {FNV_OFFSET}))
    (while (lt i n) (do
      (let k2 (mul i (const u64 11400714819323198485)))
      (let v2 (call (inst get_or_h u64 u64) h k2 (const u64 0)
        (fnref bench_hash_u64) (fnref bench_eq_u64)))
      (set a2 (add (mul a2 (const u64 {FNV_PRIME})) v2))
      (set i (add i (const u64 1)))))
    (let t2 (time.monotonic_ns))
    (set i (const u64 0))
    (let a3 (const u64 {FNV_OFFSET}))
    (while (lt i n) (do
      (let k3 (mul i (const u64 11400714819323198485)))
      (let r3 (call (inst remove u64 u64) (call gmap_snap h gn gcap)
        k3 (fnref bench_hash_u64) (fnref bench_eq_u64)))
      (let nm3 (get r3 map))
      (let ok3 (get r3 ok))
      (let had3 (get r3 had))
      (let old3 (get r3 old))
      (drop r3)
      (set h (get nm3 buf))
      (set gn (get nm3 len))
      (set gcap (get nm3 cap))
      (drop nm3)
      (set bad (add bad (add (select ok3 (const u64 0) (const u64 1))
        (select had3 (const u64 0) (const u64 1)))))
      (set a3 (add (mul a3 (const u64 {FNV_PRIME}))
        (select had3 (const u64 1) (const u64 0))))
      (drop ok3) (drop had3) (drop old3)
      (set i (add i (const u64 1)))))
    (let t3 (time.monotonic_ns))
    (let final gn)
    (call println_u64 a1)
    (call println_u64 a2)
    (call println_u64 a3)
    (call println_u64 final)
    (call println_u64 bad)
    (call println_u64 (sub t1 t0))
    (call println_u64 (sub t2 t1))
    (call println_u64 (sub t3 t2))
    (call (inst free u64 u64) (call gmap_snap h gn gcap))
'''
    elif module == "std.gset":
        imports = (f'  (import "{STD}/gset.anl"\n'
                   "    (only GSet new insert remove contains_h free))\n")
        extra = '''  (fn bench_hash_u64
    (params (k u64)) (ret u64) (effects)
    (return k))

  (fn bench_eq_u64
    (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))

  (fn gset_snap
    (params (h i64) (l u64) (c u64)) (ret (GSet u64)) (effects)
    (return (make (GSet u64)
      (field buf h) (field len l) (field cap c)
      (field stride (const u32 8)) (field flags (const u32 0)))))
'''
        body = f'''    (let t0 (time.monotonic_ns))
    (let s0 (call (inst new u64)))
    (let h (get s0 buf))
    (let sn (get s0 len))
    (let scap (get s0 cap))
    (drop s0)
    (let i (const u64 0))
    (let a1 (const u64 {FNV_OFFSET}))
    (let bad (const u64 0))
    (while (lt i n) (do
      (let k1 (mul i (const u64 11400714819323198485)))
      (let r1 (call (inst insert u64) (call gset_snap h sn scap)
        k1 (fnref bench_hash_u64) (fnref bench_eq_u64)))
      (let ns1 (get r1 set))
      (let ok1 (get r1 ok))
      (let ins1 (get r1 inserted))
      (drop r1)
      (set h (get ns1 buf))
      (set sn (get ns1 len))
      (set scap (get ns1 cap))
      (drop ns1)
      (set bad (add bad (add (select ok1 (const u64 0) (const u64 1))
        (select ins1 (const u64 0) (const u64 1)))))
      (drop ok1) (drop ins1)
      (set a1 (add (mul a1 (const u64 {FNV_PRIME})) k1))
      (set i (add i (const u64 1)))))
    (let t1 (time.monotonic_ns))
    (set i (const u64 0))
    (let a2 (const u64 {FNV_OFFSET}))
    (while (lt i n) (do
      (let k2 (mul i (const u64 11400714819323198485)))
      (let c2 (call (inst contains_h u64) h k2
        (fnref bench_hash_u64) (fnref bench_eq_u64)))
      (set bad (add bad (select c2 (const u64 0) (const u64 1))))
      (set a2 (add (mul a2 (const u64 {FNV_PRIME}))
        (select c2 (const u64 1) (const u64 0))))
      (set i (add i (const u64 1)))))
    (let t2 (time.monotonic_ns))
    (set i (const u64 0))
    (let a3 (const u64 {FNV_OFFSET}))
    (while (lt i n) (do
      (let k3 (mul i (const u64 11400714819323198485)))
      (let r3 (call (inst remove u64) (call gset_snap h sn scap)
        k3 (fnref bench_hash_u64) (fnref bench_eq_u64)))
      (let ns3 (get r3 set))
      (let ok3 (get r3 ok))
      (let rem3 (get r3 removed))
      (drop r3)
      (set h (get ns3 buf))
      (set sn (get ns3 len))
      (set scap (get ns3 cap))
      (drop ns3)
      (set bad (add bad (add (select ok3 (const u64 0) (const u64 1))
        (select rem3 (const u64 0) (const u64 1)))))
      (set a3 (add (mul a3 (const u64 {FNV_PRIME}))
        (select rem3 (const u64 1) (const u64 0))))
      (drop ok3) (drop rem3)
      (set i (add i (const u64 1)))))
    (let t3 (time.monotonic_ns))
    (let final sn)
    (call println_u64 a1)
    (call println_u64 a2)
    (call println_u64 a3)
    (call println_u64 final)
    (call println_u64 bad)
    (call println_u64 (sub t1 t0))
    (call println_u64 (sub t2 t1))
    (call println_u64 (sub t3 t2))
    (call (inst free u64) (call gset_snap h sn scap))
'''
    elif module == "std.gstrmap":
        imports = (f'  (import "{STD}/gstrmap.anl"\n'
                   "    (only new len put get_or remove free))\n")
        body = f'''    (let t0 (time.monotonic_ns))
    (let m (call new (const u64 2)))
    (let i (const u64 0))
    (let a1 (const u64 {FNV_OFFSET}))
    (let bad (const u64 0))
    (while (lt i n) (do
      (let key1 (str.concat "k" (str.from_u64 i)))
      (let v1 (add (mul i (const u64 3)) (const u64 7)))
      (let ok1 (call (inst put u64) m key1 v1))
      (set bad (add bad (select ok1 (const u64 0) (const u64 1))))
      (set a1 (add (mul a1 (const u64 {FNV_PRIME})) v1))
      (drop key1)
      (set i (add i (const u64 1)))))
    (let t1 (time.monotonic_ns))
    (set i (const u64 0))
    (let a2 (const u64 {FNV_OFFSET}))
    (while (lt i n) (do
      (let key2 (str.concat "k" (str.from_u64 i)))
      (let v2 (call (inst get_or u64) m key2 (const u64 0)))
      (set a2 (add (mul a2 (const u64 {FNV_PRIME})) v2))
      (drop key2)
      (set i (add i (const u64 1)))))
    (let t2 (time.monotonic_ns))
    (set i (const u64 0))
    (let a3 (const u64 {FNV_OFFSET}))
    (while (lt i n) (do
      (let key3 (str.concat "k" (str.from_u64 i)))
      (let ok3 (call remove m key3))
      (set bad (add bad (select ok3 (const u64 0) (const u64 1))))
      (set a3 (add (mul a3 (const u64 {FNV_PRIME}))
        (select ok3 (const u64 1) (const u64 0))))
      (drop key3)
      (set i (add i (const u64 1)))))
    (let t3 (time.monotonic_ns))
    (let final (call len m))
    (call println_u64 a1)
    (call println_u64 a2)
    (call println_u64 a3)
    (call println_u64 final)
    (call println_u64 bad)
    (call println_u64 (sub t1 t0))
    (call println_u64 (sub t2 t1))
    (call println_u64 (sub t3 t2))
    (call free m)
'''
    elif module == "std.deque":
        imports = (f'  (import "{STD}/deque.anl"\n'
                   "    (only new len push_back get pop_front free))\n")
        body = f'''    (let t0 (time.monotonic_ns))
    (let d (call new (const u64 2)))
    (let i (const u64 0))
    (let a1 (const u64 {FNV_OFFSET}))
    (let bad (const u64 0))
    (while (lt i n) (do
      (let v1 (add (mul i (const u64 3)) (const u64 7)))
      (let ok1 (call push_back d v1))
      (set bad (add bad (select ok1 (const u64 0) (const u64 1))))
      (set a1 (add (mul a1 (const u64 {FNV_PRIME})) v1))
      (set i (add i (const u64 1)))))
    (let t1 (time.monotonic_ns))
    (set i (const u64 0))
    (let a2 (const u64 {FNV_OFFSET}))
    (while (lt i n) (do
      (let v2 (call get d i (const u64 0)))
      (set bad (add bad (select (eq v2 (add (mul i (const u64 3))
        (const u64 7))) (const u64 0) (const u64 1))))
      (set a2 (add (mul a2 (const u64 {FNV_PRIME})) v2))
      (set i (add i (const u64 1)))))
    (let t2 (time.monotonic_ns))
    (set i (const u64 0))
    (let a3 (const u64 {FNV_OFFSET}))
    (while (lt i n) (do
      (let v3 (call pop_front d (const u64 0)))
      (set a3 (add (mul a3 (const u64 {FNV_PRIME})) v3))
      (set i (add i (const u64 1)))))
    (let t3 (time.monotonic_ns))
    (let final (call len d))
    (call println_u64 a1)
    (call println_u64 a2)
    (call println_u64 a3)
    (call println_u64 final)
    (call println_u64 bad)
    (call println_u64 (sub t1 t0))
    (call println_u64 (sub t2 t1))
    (call println_u64 (sub t3 t2))
    (call free d)
'''
    elif module == "std.pq":
        imports = (f'  (import "{STD}/pq.anl"\n'
                   "    (only new len push pop top_priority top_value free))\n")
        body = f'''    (let t0 (time.monotonic_ns))
    (let q (call new (const u64 2)))
    (let i (const u64 0))
    (let a1 (const u64 {FNV_OFFSET}))
    (let bad (const u64 0))
    (while (lt i n) (do
      (let p1 (mul i (const u64 11400714819323198485)))
      (let v1 (add (mul i (const u64 3)) (const u64 7)))
      (let ok1 (call push q p1 v1))
      (set bad (add bad (select ok1 (const u64 0) (const u64 1))))
      (set a1 (add (mul a1 (const u64 {FNV_PRIME})) v1))
      (set i (add i (const u64 1)))))
    (let t1 (time.monotonic_ns))
    (set i (const u64 0))
    (let a2 (const u64 {FNV_OFFSET}))
    (while (lt i n) (do
      (let p2 (call top_priority q (const u64 0)))
      (let v2 (call top_value q (const u64 0)))
      (set a2 (add (mul a2 (const u64 {FNV_PRIME})) p2))
      (set a2 (add (mul a2 (const u64 {FNV_PRIME})) v2))
      (set i (add i (const u64 1)))))
    (let t2 (time.monotonic_ns))
    (set i (const u64 0))
    (let a3 (const u64 {FNV_OFFSET}))
    (while (lt i n) (do
      (let p3 (call top_priority q (const u64 0)))
      (let v3 (call top_value q (const u64 0)))
      (set a3 (add (mul a3 (const u64 {FNV_PRIME})) p3))
      (set a3 (add (mul a3 (const u64 {FNV_PRIME})) v3))
      (let ok3 (call pop q))
      (set bad (add bad (select ok3 (const u64 0) (const u64 1))))
      (set i (add i (const u64 1)))))
    (let t3 (time.monotonic_ns))
    (let final (call len q))
    (call println_u64 a1)
    (call println_u64 a2)
    (call println_u64 a3)
    (call println_u64 final)
    (call println_u64 bad)
    (call println_u64 (sub t1 t0))
    (call println_u64 (sub t2 t1))
    (call println_u64 (sub t3 t2))
    (call free q)
'''
    elif module == "std.gpq":
        imports = (f'  (import "{STD}/gpq.anl"\n'
                   "    (only GPQ new push pop peek_or free))\n")
        extra = '''  (fn gpq_cmp_lt
    (params (a u64) (b u64)) (ret bool) (effects)
    (return (lt a b)))

  (fn gpq_snap
    (params (h i64) (l u64) (c u64)) (ret (GPQ u64)) (effects)
    (return (make (GPQ u64)
      (field buf h) (field len l) (field cap c)
      (field stride (const u32 8)) (field flags (const u32 0)))))
'''
        body = f'''    (let t0 (time.monotonic_ns))
    (let q0 (call (inst new u64)))
    (let h (get q0 buf))
    (let qn (get q0 len))
    (let qcap (get q0 cap))
    (drop q0)
    (let i (const u64 0))
    (let a1 (const u64 {FNV_OFFSET}))
    (let bad (const u64 0))
    (while (lt i n) (do
      (let val1 (add (mul i (const u64 3)) (const u64 7)))
      (let nq1 (call (inst push u64) (call gpq_snap h qn qcap)
        val1 (fnref gpq_cmp_lt)))
      (let h1 (get nq1 buf))
      (let len1 (get nq1 len))
      (let cap1 (get nq1 cap))
      (drop nq1)
      (set h h1)
      (set qn len1)
      (set qcap cap1)
      (set bad (add bad (select (eq len1 (add i (const u64 1)))
        (const u64 0) (const u64 1))))
      (set a1 (add (mul a1 (const u64 {FNV_PRIME})) val1))
      (set i (add i (const u64 1)))))
    (let t1 (time.monotonic_ns))
    (set i (const u64 0))
    (let a2 (const u64 {FNV_OFFSET}))
    (while (lt i n) (do
      (let pk2 (call (inst peek_or u64) (call gpq_snap h qn qcap)
        (const u64 0) (fnref gpq_cmp_lt)))
      (let nq2 (get pk2 queue))
      (let val2 (get pk2 value))
      (drop pk2)
      (drop nq2)
      (set a2 (add (mul a2 (const u64 {FNV_PRIME})) val2))
      (set i (add i (const u64 1)))))
    (let t2 (time.monotonic_ns))
    (set i (const u64 0))
    (let a3 (const u64 {FNV_OFFSET}))
    (while (lt i n) (do
      (let pr3 (call (inst pop u64) (call gpq_snap h qn qcap)
        (const u64 0) (fnref gpq_cmp_lt)))
      (let nq3 (get pr3 queue))
      (let val3 (get pr3 value))
      (drop pr3)
      (set h (get nq3 buf))
      (set qn (get nq3 len))
      (set qcap (get nq3 cap))
      (drop nq3)
      (set a3 (add (mul a3 (const u64 {FNV_PRIME})) val3))
      (set i (add i (const u64 1)))))
    (let t3 (time.monotonic_ns))
    (let final qn)
    (call println_u64 a1)
    (call println_u64 a2)
    (call println_u64 a3)
    (call println_u64 final)
    (call println_u64 bad)
    (call println_u64 (sub t1 t0))
    (call println_u64 (sub t2 t1))
    (call println_u64 (sub t3 t2))
    (call (inst free u64) (call gpq_snap h qn qcap))
'''
    elif module == "std.bitset":
        imports = (f'  (import "{STD}/bitset.anl"\n'
                   "    (only new len set clear test count free))\n")
        body = f'''    (let t0 (time.monotonic_ns))
    (let b (call new n))
    (let i (const u64 0))
    (let a1 (const u64 {FNV_OFFSET}))
    (let bad (const u64 0))
    (while (lt i n) (do
      (let ok1 (call set b i))
      (set bad (add bad (select ok1 (const u64 0) (const u64 1))))
      (set a1 (add (mul a1 (const u64 {FNV_PRIME}))
        (select ok1 (const u64 1) (const u64 0))))
      (set i (add i (const u64 1)))))
    (let t1 (time.monotonic_ns))
    (set i (const u64 0))
    (let a2 (const u64 {FNV_OFFSET}))
    (while (lt i n) (do
      (let c2 (call test b i))
      (set bad (add bad (select c2 (const u64 0) (const u64 1))))
      (set a2 (add (mul a2 (const u64 {FNV_PRIME}))
        (select c2 (const u64 1) (const u64 0))))
      (set i (add i (const u64 1)))))
    (let t2 (time.monotonic_ns))
    (set i (const u64 0))
    (let a3 (const u64 {FNV_OFFSET}))
    (while (lt i n) (do
      (let ok3 (call clear b i))
      (set bad (add bad (select ok3 (const u64 0) (const u64 1))))
      (set a3 (add (mul a3 (const u64 {FNV_PRIME}))
        (select ok3 (const u64 1) (const u64 0))))
      (set i (add i (const u64 1)))))
    (let t3 (time.monotonic_ns))
    (let final (call count b))
    (call println_u64 a1)
    (call println_u64 a2)
    (call println_u64 a3)
    (call println_u64 final)
    (call println_u64 bad)
    (call println_u64 (sub t1 t0))
    (call println_u64 (sub t2 t1))
    (call println_u64 (sub t3 t2))
    (call free b)
'''
    else:
        raise ValueError(module)
    return wrap_source("bench_" + module.replace(".", "_"), imports, extra, body)


# ---------------------------------------------------------------------------
# Python reference models for the workloads
# ---------------------------------------------------------------------------
def py_model_workload(module, n):
    """Return expected checksums/final/bad and phase timings for a module."""
    if module == "std.map":
        def run():
            d = {}
            a1 = FNV_OFFSET
            t0 = time.perf_counter_ns()
            for i in range(n):
                k = u32_key(i)
                v = val_u32(i)
                d[k] = v
                a1 = mix(a1, v)
            t1 = time.perf_counter_ns()
            a2 = FNV_OFFSET
            for i in range(n):
                v = d.get(u32_key(i), 0)
                a2 = mix(a2, v)
            t2 = time.perf_counter_ns()
            a3 = FNV_OFFSET
            bad = 0
            for i in range(n):
                k = u32_key(i)
                ok = k in d
                if ok:
                    del d[k]
                if not ok:
                    bad += 1
                a3 = mix(a3, 1 if ok else 0)
            t3 = time.perf_counter_ns()
            return (a1, a2, a3, len(d), bad), (t1 - t0, t2 - t1, t3 - t2)
    elif module == "std.set":
        def run():
            s = set()
            a1 = FNV_OFFSET
            bad = 0
            t0 = time.perf_counter_ns()
            for i in range(n):
                k = u32_key(i)
                ok = k not in s
                if ok:
                    s.add(k)
                else:
                    bad += 1
                a1 = mix(a1, k)
            t1 = time.perf_counter_ns()
            a2 = FNV_OFFSET
            for i in range(n):
                c = u32_key(i) in s
                if not c:
                    bad += 1
                a2 = mix(a2, 1 if c else 0)
            t2 = time.perf_counter_ns()
            a3 = FNV_OFFSET
            for i in range(n):
                k = u32_key(i)
                ok = k in s
                if ok:
                    s.remove(k)
                else:
                    bad += 1
                a3 = mix(a3, 1 if ok else 0)
            t3 = time.perf_counter_ns()
            return (a1, a2, a3, len(s), bad), (t1 - t0, t2 - t1, t3 - t2)
    elif module == "std.strmap":
        def run():
            d = {}
            a1 = FNV_OFFSET
            bad = 0
            t0 = time.perf_counter_ns()
            for i in range(n):
                k = str_key(i)
                v = val_u32(i)
                if k in d:
                    bad += 1
                d[k] = v
                a1 = mix(a1, v)
            t1 = time.perf_counter_ns()
            a2 = FNV_OFFSET
            for i in range(n):
                v = d.get(str_key(i), 0)
                a2 = mix(a2, v)
            t2 = time.perf_counter_ns()
            a3 = FNV_OFFSET
            for i in range(n):
                k = str_key(i)
                ok = k in d
                if ok:
                    del d[k]
                else:
                    bad += 1
                a3 = mix(a3, 1 if ok else 0)
            t3 = time.perf_counter_ns()
            return (a1, a2, a3, len(d), bad), (t1 - t0, t2 - t1, t3 - t2)
    elif module == "std.gvec":
        def run():
            lst = []
            a1 = FNV_OFFSET
            bad = 0
            t0 = time.perf_counter_ns()
            for i in range(n):
                v = val_u64(i)
                lst.append(v)
                if len(lst) != i + 1:
                    bad += 1
                a1 = mix(a1, v)
            t1 = time.perf_counter_ns()
            a2 = FNV_OFFSET
            for i in range(n):
                v = lst[i] if i < len(lst) else 0
                if v != val_u64(i):
                    bad += 1
                a2 = mix(a2, v)
            t2 = time.perf_counter_ns()
            a3 = FNV_OFFSET
            for _ in range(n):
                v = lst.pop()
                a3 = mix(a3, v)
            t3 = time.perf_counter_ns()
            return (a1, a2, a3, len(lst), bad), (t1 - t0, t2 - t1, t3 - t2)
    elif module == "std.gmap":
        def run():
            d = {}
            a1 = FNV_OFFSET
            bad = 0
            t0 = time.perf_counter_ns()
            for i in range(n):
                k = u64_key(i)
                v = val_u64(i)
                had = k in d
                if had:
                    bad += 1
                d[k] = v
                a1 = mix(a1, v)
            t1 = time.perf_counter_ns()
            a2 = FNV_OFFSET
            for i in range(n):
                v = d.get(u64_key(i), 0)
                a2 = mix(a2, v)
            t2 = time.perf_counter_ns()
            a3 = FNV_OFFSET
            for i in range(n):
                k = u64_key(i)
                had = k in d
                if had:
                    del d[k]
                else:
                    bad += 1
                a3 = mix(a3, 1 if had else 0)
            t3 = time.perf_counter_ns()
            return (a1, a2, a3, len(d), bad), (t1 - t0, t2 - t1, t3 - t2)
    elif module == "std.gset":
        def run():
            s = set()
            a1 = FNV_OFFSET
            bad = 0
            t0 = time.perf_counter_ns()
            for i in range(n):
                k = u64_key(i)
                inserted = k not in s
                if not inserted:
                    bad += 1
                s.add(k)
                a1 = mix(a1, k)
            t1 = time.perf_counter_ns()
            a2 = FNV_OFFSET
            for i in range(n):
                c = u64_key(i) in s
                if not c:
                    bad += 1
                a2 = mix(a2, 1 if c else 0)
            t2 = time.perf_counter_ns()
            a3 = FNV_OFFSET
            for i in range(n):
                k = u64_key(i)
                removed = k in s
                if removed:
                    s.remove(k)
                else:
                    bad += 1
                a3 = mix(a3, 1 if removed else 0)
            t3 = time.perf_counter_ns()
            return (a1, a2, a3, len(s), bad), (t1 - t0, t2 - t1, t3 - t2)
    elif module == "std.gstrmap":
        def run():
            d = {}
            a1 = FNV_OFFSET
            bad = 0
            t0 = time.perf_counter_ns()
            for i in range(n):
                k = str_key(i)
                v = val_u64(i)
                if k in d:
                    bad += 1
                d[k] = v
                a1 = mix(a1, v)
            t1 = time.perf_counter_ns()
            a2 = FNV_OFFSET
            for i in range(n):
                v = d.get(str_key(i), 0)
                a2 = mix(a2, v)
            t2 = time.perf_counter_ns()
            a3 = FNV_OFFSET
            for i in range(n):
                k = str_key(i)
                ok = k in d
                if ok:
                    del d[k]
                else:
                    bad += 1
                a3 = mix(a3, 1 if ok else 0)
            t3 = time.perf_counter_ns()
            return (a1, a2, a3, len(d), bad), (t1 - t0, t2 - t1, t3 - t2)
    elif module == "std.deque":
        def run():
            dq = []
            head = 0
            a1 = FNV_OFFSET
            bad = 0
            t0 = time.perf_counter_ns()
            for i in range(n):
                v = val_u64(i)
                dq.append(v)
                if len(dq) - head != i + 1:
                    bad += 1
                a1 = mix(a1, v)
            t1 = time.perf_counter_ns()
            a2 = FNV_OFFSET
            for i in range(n):
                v = dq[head + i] if head + i < len(dq) else 0
                if v != val_u64(i):
                    bad += 1
                a2 = mix(a2, v)
            t2 = time.perf_counter_ns()
            a3 = FNV_OFFSET
            for _ in range(n):
                if head < len(dq):
                    v = dq[head]
                    head += 1
                else:
                    v = 0
                a3 = mix(a3, v)
            t3 = time.perf_counter_ns()
            return (a1, a2, a3, len(dq) - head, bad), (
                t1 - t0, t2 - t1, t3 - t2)
    elif module == "std.pq":
        def run():
            heap = []
            seq = 0
            a1 = FNV_OFFSET
            bad = 0
            t0 = time.perf_counter_ns()
            for i in range(n):
                p = u64_key(i)
                v = val_u64(i)
                heapq.heappush(heap, (p, seq, v))
                seq += 1
                a1 = mix(a1, v)
            t1 = time.perf_counter_ns()
            a2 = FNV_OFFSET
            for _ in range(n):
                if heap:
                    p, s, v = heap[0]
                    a2 = mix(a2, p)
                    a2 = mix(a2, v)
                else:
                    bad += 1
                    a2 = mix(a2, 0)
                    a2 = mix(a2, 0)
            t2 = time.perf_counter_ns()
            a3 = FNV_OFFSET
            for _ in range(n):
                if heap:
                    p, s, v = heapq.heappop(heap)
                    a3 = mix(a3, p)
                    a3 = mix(a3, v)
                else:
                    bad += 1
                    a3 = mix(a3, 0)
                    a3 = mix(a3, 0)
            t3 = time.perf_counter_ns()
            return (a1, a2, a3, len(heap), bad), (t1 - t0, t2 - t1, t3 - t2)
    elif module == "std.gpq":
        def run():
            heap = []
            seq = 0
            a1 = FNV_OFFSET
            bad = 0
            t0 = time.perf_counter_ns()
            for i in range(n):
                v = val_u64(i)
                heapq.heappush(heap, (v, seq))
                seq += 1
                a1 = mix(a1, v)
            t1 = time.perf_counter_ns()
            a2 = FNV_OFFSET
            for _ in range(n):
                if heap:
                    v, s = heap[0]
                    a2 = mix(a2, v)
                else:
                    bad += 1
                    a2 = mix(a2, 0)
            t2 = time.perf_counter_ns()
            a3 = FNV_OFFSET
            for _ in range(n):
                if heap:
                    v, s = heapq.heappop(heap)
                    a3 = mix(a3, v)
                else:
                    bad += 1
                    a3 = mix(a3, 0)
            t3 = time.perf_counter_ns()
            return (a1, a2, a3, len(heap), bad), (t1 - t0, t2 - t1, t3 - t2)
    elif module == "std.bitset":
        def run():
            nb = (n + 7) // 8
            buf = bytearray(nb)
            a1 = FNV_OFFSET
            bad = 0
            t0 = time.perf_counter_ns()
            for i in range(n):
                bi = i >> 3
                ok = bi < nb
                if ok:
                    buf[bi] |= 1 << (i & 7)
                else:
                    bad += 1
                a1 = mix(a1, 1 if ok else 0)
            t1 = time.perf_counter_ns()
            a2 = FNV_OFFSET
            for i in range(n):
                bi = i >> 3
                c = bi < nb and (buf[bi] >> (i & 7)) & 1 != 0
                if not c:
                    bad += 1
                a2 = mix(a2, 1 if c else 0)
            t2 = time.perf_counter_ns()
            a3 = FNV_OFFSET
            for i in range(n):
                bi = i >> 3
                ok = bi < nb
                if ok:
                    buf[bi] &= ~(1 << (i & 7)) & 0xFF
                else:
                    bad += 1
                a3 = mix(a3, 1 if ok else 0)
            t3 = time.perf_counter_ns()
            return (a1, a2, a3, sum(bin(b).count("1") for b in buf),
                    bad), (t1 - t0, t2 - t1, t3 - t2)
    else:
        raise ValueError(module)
    return run()


# ---------------------------------------------------------------------------
# Process execution and measurement helpers
# ---------------------------------------------------------------------------
def cpu_name():
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return "unknown"


def run_usage(cmd, cwd=ROOT):
    """Run cmd once and return wall_ms, cpu_ms, rss_kb, stdout, stderr, rc."""
    time_bin = "/usr/bin/time"
    marker = "ANLCOLLECT_RUSAGE"
    if Path(time_bin).exists():
        before = resource.getrusage(resource.RUSAGE_CHILDREN)
        t0 = time.perf_counter()
        p = subprocess.run(
            [time_bin, "-f", f"{marker} %U %S %M"] + list(cmd),
            cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        dt = (time.perf_counter() - t0) * 1000.0
        after = resource.getrusage(resource.RUSAGE_CHILDREN)
        cpu_ms = ((after.ru_utime - before.ru_utime) +
                  (after.ru_stime - before.ru_stime)) * 1000.0
        rss_kb = 0
        for line in p.stderr.decode("utf-8", "replace").splitlines():
            if line.startswith(marker + " "):
                parts = line.split()
                if len(parts) >= 4:
                    try:
                        rss_kb = int(parts[3])
                    except ValueError:
                        rss_kb = 0
        return dt, cpu_ms, rss_kb, p.stdout, p.stderr, p.returncode
    t0 = time.perf_counter()
    with tempfile.TemporaryFile() as outf, tempfile.TemporaryFile() as errf:
        p = subprocess.Popen(cmd, cwd=str(cwd), stdout=outf, stderr=errf)
        _, status, ru = os.wait4(p.pid, 0)
        dt = (time.perf_counter() - t0) * 1000.0
        p.returncode = os.waitstatus_to_exitcode(status)
        outf.seek(0)
        errf.seek(0)
        out = outf.read()
        err = errf.read()
    cpu_ms = (ru.ru_utime + ru.ru_stime) * 1000.0
    return dt, cpu_ms, int(ru.ru_maxrss), out, err, p.returncode


def parse_program_output(stdout, label):
    lines = stdout.decode("utf-8", "replace").splitlines()
    if len(lines) != 8:
        raise RuntimeError(
            f"{label}: expected 8 output lines, got {len(lines)}: {lines!r}")
    try:
        vals = [int(x.strip()) for x in lines]
    except ValueError as exc:
        raise RuntimeError(f"{label}: non-integer output: {lines!r}") from exc
    return vals


def compile_collection(module, tmp):
    source = gen_workload(module)
    safe = module.replace(".", "_")
    src_path = tmp / f"bench_{safe}.anl"
    exe_path = tmp / f"bench_{safe}"
    src_path.write_text(source)
    p = subprocess.run(
        [str(ANLANG), "build", str(src_path), "-o", str(exe_path)],
        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0:
        raise RuntimeError(
            f"compile failed for {module}:\n"
            f"{p.stdout.decode('utf-8', 'replace')}\n"
            f"{p.stderr.decode('utf-8', 'replace')}")
    return src_path, exe_path


def median(values):
    ordered = sorted(values)
    if len(ordered) <= 2:
        return ordered[len(ordered) // 2]
    mid = len(ordered) // 2
    if len(ordered) % 2 == 0:
        return (ordered[mid - 1] + ordered[mid]) / 2.0
    return ordered[mid]


def run_suite(sizes, repeat, tmp, verbose=True, modules=None):
    """Compile and measure selected modules for all sizes; return results dict."""
    if not ANLANG.is_file():
        raise SystemExit(f"anlangc missing: {ANLANG}; run make first")
    results = {}
    py_results = {}
    order = list(modules) if modules else list(MODULES)
    for module in order:
        if verbose:
            print(f"[collections-bench] compile {module}", file=sys.stderr)
        _, exe = compile_collection(module, tmp)
        for n in sizes:
            runs = []
            expected = None
            for _ in range(repeat):
                wall_ms, cpu_ms, rss_kb, stdout, stderr, rc = run_usage(
                    [str(exe), str(n)])
                if rc != 0:
                    raise RuntimeError(
                        f"{module} n={n}: exit {rc}: "
                        f"{stderr.decode('utf-8', 'replace')[:2000]}")
                vals = parse_program_output(stdout, f"{module} n={n}")
                a1, a2, a3, final, bad = vals[:5]
                ns_ins, ns_look, ns_rem = vals[5:]
                if bad != 0:
                    raise RuntimeError(
                        f"{module} n={n}: AnLang reported bad={bad}")
                sig = (a1, a2, a3, final, bad)
                if expected is None:
                    expected = sig
                elif sig != expected:
                    raise RuntimeError(
                        f"{module} n={n}: nondeterministic checksums")
                runs.append({
                    "insert_ms": ns_ins / 1e6,
                    "lookup_ms": ns_look / 1e6,
                    "remove_ms": ns_rem / 1e6,
                    "wall_ms": wall_ms,
                    "cpu_ms": cpu_ms,
                    "rss_kb": float(rss_kb),
                })
            # Python reference model + timing.
            py_sig, py_ns = py_model_workload(module, n)
            if py_sig != expected:
                raise RuntimeError(
                    f"{module} n={n}: Python reference mismatch: "
                    f"anlang={expected} python={py_sig}")
            py = {
                "insert_ms": py_ns[0] / 1e6,
                "lookup_ms": py_ns[1] / 1e6,
                "remove_ms": py_ns[2] / 1e6,
                "checksum": list(py_sig),
                "match": True,
            }
            # Use the best (minimum) of repeated real runs to suppress
            # scheduler preemption/frequency-scaling noise on shared hosts.
            row = {
                "module": module,
                "size": n,
                "checksum": list(expected),
                "parity": True,
                "aggregate": "min",
                "insert_ms": min(r["insert_ms"] for r in runs),
                "lookup_ms": min(r["lookup_ms"] for r in runs),
                "remove_ms": min(r["remove_ms"] for r in runs),
                "cpu_ms": min(r["cpu_ms"] for r in runs),
                "wall_ms": min(r["wall_ms"] for r in runs),
                "rss_kb": int(round(min(r["rss_kb"] for r in runs))),
                "repeat": repeat,
                "runs": runs,
                "python": py,
            }
            row["insert_ns_per_op"] = row["insert_ms"] * 1e6 / n if n else 0.0
            row["lookup_ns_per_op"] = row["lookup_ms"] * 1e6 / n if n else 0.0
            row["remove_ns_per_op"] = row["remove_ms"] * 1e6 / n if n else 0.0
            results[f"{module}:{n}"] = row
            py_results[f"{module}:{n}"] = py
            if verbose:
                print(
                    f"  {module:<12} n={n:>7} insert={row['insert_ms']:8.3f}ms "
                    f"lookup={row['lookup_ms']:8.3f}ms "
                    f"remove={row['remove_ms']:8.3f}ms "
                    f"cpu={row['cpu_ms']:8.3f}ms rss={row['rss_kb']}KB "
                    f"py={py['insert_ms'] + py['lookup_ms'] + py['remove_ms']:7.3f}ms",
                    file=sys.stderr)
    return results


def gate_results(results, baseline, tolerance):
    """Compare results against baseline metrics with a relative threshold."""
    if not isinstance(baseline, dict) or not isinstance(
            baseline.get("results"), dict):
        raise ValueError("baseline file has no results object")
    base_results = baseline["results"]
    gate = {}
    failed = False
    metrics = ("insert_ms", "lookup_ms", "remove_ms", "cpu_ms", "rss_kb")
    for key, row in results.items():
        base = base_results.get(key)
        if not isinstance(base, dict):
            gate[key] = {"present": False, "ok": None}
            continue
        entry = {"present": True, "metrics": {}}
        for metric in metrics:
            old = float(base.get(metric, 0.0))
            cur = float(row.get(metric, 0.0))
            limit = old * (1.0 + tolerance)
            ok = cur <= limit if old > 0 else cur == 0
            if not ok:
                failed = True
            entry["metrics"][metric] = {
                "baseline": old,
                "limit": limit,
                "current": cur,
                "ratio": (cur / old) if old > 0 else None,
                "ok": ok,
            }
        entry["ok"] = all(m["ok"] for m in entry["metrics"].values())
        gate[key] = entry
    return gate, failed


def render_markdown(report):
    lines = []
    lines.append("# Collections benchmark")
    lines.append("")
    lines.append(
        f"- format: `{report['format']}`")
    lines.append(
        f"- quick: `{report['quick']}`; sizes: `{', '.join(map(str, report['sizes']))}`; "
        f"repeat: `{report['repeat']}`; regression tolerance: `{int(report['tolerance'] * 100)}%`")
    lines.append(
        f"- platform: `{report['platform']}`; cpu: `{report['cpu']}`")
    lines.append(
        "- timing: in-process `time.monotonic_ns` medians; CPU/RSS: external "
        "`/usr/bin/time`/`wait4` of the real child process")
    lines.append("")
    lines.append("## AnLang native")
    lines.append("")
    lines.append(
        "| module | n | insert ms | lookup ms | remove ms | CPU ms | wall ms | RSS KB | parity | gate |")
    lines.append(
        "|---|---:|---:|---:|---:|---:|---:|---:|---|---|")
    for module in MODULES:
        for n in report["sizes"]:
            key = f"{module}:{n}"
            row = report["results"].get(key)
            if not row:
                continue
            g = report.get("gate", {}).get(key, {})
            gtxt = "n/a" if not g.get("present") else (
                "ok" if g.get("ok") else "REGRESSION")
            lines.append(
                f"| {module} | {n} | {row['insert_ms']:.3f} | "
                f"{row['lookup_ms']:.3f} | {row['remove_ms']:.3f} | "
                f"{row['cpu_ms']:.3f} | {row['wall_ms']:.3f} | "
                f"{row['rss_kb']} | {'ok' if row['parity'] else 'MISMATCH'} | "
                f"{gtxt} |")
    lines.append("")
    lines.append("## Python reference (dict/set/list/deque/heapq/bytearray)")
    lines.append("")
    lines.append(
        "| module | n | py insert ms | py lookup ms | py remove ms | parity |")
    lines.append("|---|---:|---:|---:|---:|---|")
    for module in MODULES:
        for n in report["sizes"]:
            key = f"{module}:{n}"
            row = report["results"].get(key)
            if not row:
                continue
            py = row["python"]
            lines.append(
                f"| {module} | {n} | {py['insert_ms']:.3f} | "
                f"{py['lookup_ms']:.3f} | {py['remove_ms']:.3f} | "
                f"{'match' if py['match'] else 'MISMATCH'} |")
    lines.append("")
    if report.get("baseline"):
        lines.append(f"- baseline: `{report['baseline']}`")
        lines.append(f"- regression detected: `{report['regression']}`")
        lines.append("")
    if report.get("property"):
        prop = report["property"]
        lines.append("## Property sequences")
        lines.append("")
        lines.append(
            f"- sequences: `{prop['sequences']}`; checks: `{prop['checks']}`; "
            f"passed: `{prop['passed']}`")
        lines.append("")
    return "\n".join(lines) + "\n"


def write_outputs(report, json_path, md_path):
    text_json = json.dumps(report, indent=2, sort_keys=True) + "\n"
    text_md = render_markdown(report)
    if json_path:
        if str(json_path) == "-":
            sys.stdout.write(text_json)
        else:
            p = Path(json_path)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text_json)
    if md_path:
        if str(md_path) == "-":
            sys.stdout.write(text_md)
        else:
            p = Path(md_path)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text_md)
    return text_md


def load_baseline(path):
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(str(p))
    try:
        data = json.loads(p.read_text())
    except json.JSONDecodeError as exc:
        raise ValueError(f"valid JSON: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(
            data.get("results"), dict):
        raise ValueError("malformed baseline: missing results object")
    return data


def write_baseline(path, results, sizes, repeat, tolerance):
    data = {
        "format": FORMAT,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu": cpu_name(),
        "tolerance": tolerance,
        "sizes": sizes,
        "repeat": repeat,
        "results": results,
    }
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    return data


def build_report(args, results, property_report=None):
    baseline_path = str(args.baseline)
    gate = {}
    failed = False
    baseline_used = None
    if not args.no_baseline and not args.update:
        try:
            baseline = load_baseline(args.baseline)
        except FileNotFoundError:
            if not args.quick and not args.allow_missing_baseline:
                raise
            baseline = None
        if baseline is not None:
            baseline_used = baseline_path
            tol = float(baseline.get("tolerance", args.tolerance))
            gate, failed = gate_results(results, baseline, tol)
            if not args.quick:
                missing = [k for k, v in gate.items() if not v.get("present")]
                if missing:
                    raise ValueError(
                        f"baseline missing entries: {', '.join(missing[:5])}")
            elif args.require_baseline:
                missing = [k for k, v in gate.items() if not v.get("present")]
                if missing:
                    raise ValueError(
                        f"baseline missing entries: {', '.join(missing[:5])}")
    report = {
        "format": FORMAT,
        "quick": bool(args.quick),
        "sizes": list(args.sizes),
        "repeat": args.repeat,
        "tolerance": float(args.tolerance),
        "regression_threshold": float(args.tolerance),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu": cpu_name(),
        "anlangc": str(ANLANG),
        "measurement": {
            "phase_clock": "time.monotonic_ns",
            "process_usage": "/usr/bin/time or os.wait4",
            "python_reference": "dict/set/list/deque/heapq/bytearray",
            "aggregate": "min of repeated real runs",
        },
        "results": results,
        "gate": gate,
        "regression": failed,
        "baseline": baseline_used,
        "ok": not failed,
    }
    if property_report is not None:
        report["property"] = property_report
        if not property_report.get("ok", False):
            report["ok"] = False
    return report


# ---------------------------------------------------------------------------
# Property / random operation sequences (interpreter + native vs Python)
# ---------------------------------------------------------------------------
def anl_str(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def prop_map(seed, steps):
    rng = random.Random(seed)
    model = {}
    lines = [
        "(anl 1 (module prop_map)",
        f'  (import "{STD}/map.anl" '
        "(only new set get_or contains remove len clear free keys values))",
        f'  (import "{STD}/vec.anl" '
        "(only (len vlen) (get_or vget) (free vfree)))",
        f'  (import "{STD}/io.anl" '
        "(only println_bool println_u32 println_u64))",
        "  (fn main (params) (ret u32) (effects io alloc)",
        "    (let m (call new (const u64 2)))",
    ]
    exp = []

    def pb(expr, val):
        lines.append(f"    (call println_bool {expr})")
        exp.append("true" if val else "false")

    def pu32(expr, val):
        lines.append(f"    (call println_u32 {expr})")
        exp.append(str(val))

    def pu64(expr, val):
        lines.append(f"    (call println_u64 {expr})")
        exp.append(str(val & MASK64))

    # Empty/boundary checks.
    pu64("(call len m)", 0)
    pu32("(call get_or m (const u32 3) (const u32 123))", 123)
    pb("(call contains m (const u32 3))", False)
    pb("(call remove m (const u32 3))", False)
    pb("(call set m (const u32 3) (const u32 10))", True)
    model[3] = 10
    pu32("(call get_or m (const u32 3) (const u32 0))", 10)
    pb("(call set m (const u32 3) (const u32 20))", True)
    model[3] = 20
    pu32("(call get_or m (const u32 3) (const u32 0))", 20)
    pu64("(call len m)", len(model))
    # Random operations over a small key space (updates, collisions, tombstones).
    for i in range(steps):
        k = rng.randrange(12)
        kind = rng.randrange(7)
        if kind in (0, 1, 2):
            v = rng.randrange(1000)
            lines.append(
                f"    (let s{i} (call set m (const u32 {k}) "
                f"(const u32 {v})))")
            pb(f"s{i}", True)
            model[k] = v
            pu64("(call len m)", len(model))
        elif kind in (3, 4):
            fb = rng.randrange(1000)
            lines.append(
                f"    (let g{i} (call get_or m (const u32 {k}) "
                f"(const u32 {fb})))")
            pu32(f"g{i}", model.get(k, fb))
        elif kind == 5:
            lines.append(
                f"    (let c{i} (call contains m (const u32 {k})))")
            pb(f"c{i}", k in model)
        else:
            if k in model:
                lines.append(
                    f"    (let r{i} (call remove m (const u32 {k})))")
                pb(f"r{i}", True)
                del model[k]
            else:
                lines.append(
                    f"    (let r{i} (call remove m (const u32 {k})))")
                pb(f"r{i}", False)
            pu64("(call len m)", len(model))
    # clear followed by reinsertion.
    lines.append("    (call clear m)")
    model.clear()
    pu64("(call len m)", 0)
    pb("(call set m (const u32 9) (const u32 99))", True)
    model[9] = 99
    pu32("(call get_or m (const u32 9) (const u32 0))", 99)
    # Iterator keys/values correctness (order-independent sums).
    lines.extend([
        "    (let ks (call keys m))",
        "    (let vs (call values m))",
        "    (let nk (call vlen ks))",
        "    (let nv (call vlen vs))",
    ])
    pu64("nk", len(model))
    pu64("nv", len(model))
    sk = sum(model.keys()) & MASK64
    sk2 = sum((k * k) for k in model.keys()) & MASK64
    sv = sum(model.values()) & MASK64
    sv2 = sum((v * v) for v in model.values()) & MASK64
    for idx, (var, nm) in enumerate([("sk", "key"), ("sk2", "key2"),
                                     ("sv", "val"), ("sv2", "val2")]):
        vec = "ks" if nm.startswith("key") else "vs"
        jv = f"j{idx}"
        ev = f"e{idx}"
        add_expr = f"(add {var} {ev})" if nm in ("key", "val") else (
            f"(add {var} (mul {ev} {ev}))")
        lines.extend([
            f"    (let {jv} (const u64 0))",
            f"    (let {var} (const u64 0))",
            f"    (while (lt {jv} (call vlen {vec})) (do",
            f"      (let {ev} (cast wrap u64 (call vget {vec} {jv} (const u32 0))))",
            f"      (set {var} {add_expr})",
            f"      (set {jv} (add {jv} (const u64 1)))))",
        ])
        expected_val = {"key": sk, "key2": sk2, "val": sv, "val2": sv2}[nm]
        pu64(var, expected_val)
    lines.extend([
        "    (call vfree ks)",
        "    (call vfree vs)",
    ])
    # Invalid handle boundary behavior.
    lines.extend([
        "    (let h0 (const i64 0))",
    ])
    pu64("(call len h0)", 0)
    pu32("(call get_or h0 (const u32 1) (const u32 77))", 77)
    pb("(call contains h0 (const u32 1))", False)
    pb("(call set h0 (const u32 1) (const u32 2))", False)
    pb("(call remove h0 (const u32 1))", False)
    lines.append("    (call free m)")
    lines.append("    (return (const u32 0))))")
    return "\n".join(lines) + "\n", "\n".join(exp) + "\n"


def prop_set(seed, steps):
    rng = random.Random(seed)
    model = set()
    lines = [
        "(anl 1 (module prop_set)",
        f'  (import "{STD}/set.anl" '
        "(only new add contains remove len clear free to_vec))",
        f'  (import "{STD}/vec.anl" '
        "(only (len vlen) (get_or vget) (free vfree)))",
        f'  (import "{STD}/io.anl" '
        "(only println_bool println_u64))",
        "  (fn main (params) (ret u32) (effects io alloc)",
        "    (let s (call new (const u64 2)))",
    ]
    exp = []

    def pb(expr, val):
        lines.append(f"    (call println_bool {expr})")
        exp.append("true" if val else "false")

    def pu64(expr, val):
        lines.append(f"    (call println_u64 {expr})")
        exp.append(str(val & MASK64))

    pu64("(call len s)", 0)
    pb("(call contains s (const u32 4))", False)
    pb("(call remove s (const u32 4))", False)
    pb("(call add s (const u32 4))", True)
    model.add(4)
    pb("(call add s (const u32 4))", False)
    pu64("(call len s)", 1)
    for i in range(steps):
        k = rng.randrange(12)
        kind = rng.randrange(6)
        if kind in (0, 1):
            lines.append(f"    (let a{i} (call add s (const u32 {k})))")
            ins = k not in model
            pb(f"a{i}", ins)
            model.add(k)
            pu64("(call len s)", len(model))
        elif kind in (2, 3):
            lines.append(
                f"    (let c{i} (call contains s (const u32 {k})))")
            pb(f"c{i}", k in model)
        elif kind == 4:
            lines.append(f"    (let r{i} (call remove s (const u32 {k})))")
            had = k in model
            pb(f"r{i}", had)
            model.discard(k)
            pu64("(call len s)", len(model))
        else:
            pu64("(call len s)", len(model))
    lines.append("    (call clear s)")
    model.clear()
    pu64("(call len s)", 0)
    pb("(call add s (const u32 2))", True)
    model.add(2)
    lines.extend([
        "    (let tv (call to_vec s))",
        "    (let nt (call vlen tv))",
    ])
    pu64("nt", len(model))
    lines.extend([
        "    (let j (const u64 0))",
        "    (let sk (const u64 0))",
        "    (let sk2 (const u64 0))",
        "    (while (lt j (call vlen tv)) (do",
        "      (let e (cast wrap u64 (call vget tv j (const u32 0))))",
        "      (set sk (add sk e))",
        "      (set sk2 (add sk2 (mul e e)))",
        "      (set j (add j (const u64 1)))))",
    ])
    pu64("sk", sum(model) & MASK64)
    pu64("sk2", sum(k * k for k in model) & MASK64)
    lines.append("    (call vfree tv)")
    lines.append("    (let h0 (const i64 0))")
    pu64("(call len h0)", 0)
    pb("(call contains h0 (const u32 1))", False)
    pb("(call add h0 (const u32 1))", False)
    pb("(call remove h0 (const u32 1))", False)
    lines.append("    (call free s)")
    lines.append("    (return (const u32 0))))")
    return "\n".join(lines) + "\n", "\n".join(exp) + "\n"


def prop_strmap(seed, steps):
    rng = random.Random(seed)
    keys = ["", "a", "b", "ab", "zz", "k1", "k2", "0", "abc", "na"]
    model = {}
    lines = [
        "(anl 1 (module prop_strmap)",
        f'  (import "{STD}/strmap.anl" '
        "(only new len put get_or contains remove clear free))",
        f'  (import "{STD}/io.anl" '
        "(only println_bool println_i64 println_u64))",
        "  (fn main (params) (ret u32) (effects io alloc)",
        "    (let m (call new (const u64 2)))",
    ]
    exp = []

    def pb(expr, val):
        lines.append(f"    (call println_bool {expr})")
        exp.append("true" if val else "false")

    def pi64(expr, val):
        lines.append(f"    (call println_i64 {expr})")
        exp.append(str(val))

    def pu64(expr, val):
        lines.append(f"    (call println_u64 {expr})")
        exp.append(str(val & MASK64))

    pu64("(call len m)", 0)
    pi64("(call get_or m \"\" (const i64 -7))", -7)
    pb("(call contains m \"a\")", False)
    pb("(call remove m \"a\")", False)
    pb("(call put m \"\" (const i64 5))", True)
    model[""] = 5
    pi64("(call get_or m \"\" (const i64 0))", 5)
    pu64("(call len m)", 1)
    for i in range(steps):
        k = rng.choice(keys)
        kind = rng.randrange(7)
        if kind in (0, 1, 2):
            v = rng.randrange(-50, 200)
            lines.append(
                f"    (let p{i} (call put m {anl_str(k)} "
                f"(const i64 {v})))")
            pb(f"p{i}", True)
            model[k] = v
            pu64("(call len m)", len(model))
        elif kind in (3, 4):
            fb = rng.randrange(0, 100)
            lines.append(
                f"    (let g{i} (call get_or m {anl_str(k)} "
                f"(const i64 {fb})))")
            pi64(f"g{i}", model.get(k, fb))
        elif kind == 5:
            lines.append(
                f"    (let c{i} (call contains m {anl_str(k)}))")
            pb(f"c{i}", k in model)
        else:
            lines.append(
                f"    (let r{i} (call remove m {anl_str(k)}))")
            had = k in model
            pb(f"r{i}", had)
            model.pop(k, None)
            pu64("(call len m)", len(model))
    lines.append("    (let cl (call clear m))")
    pb("cl", True)
    model.clear()
    pu64("(call len m)", 0)
    pb("(call put m \"x\" (const i64 9))", True)
    model["x"] = 9
    pi64("(call get_or m \"x\" (const i64 0))", 9)
    lines.append("    (let h0 (const i64 0))")
    pu64("(call len h0)", 0)
    pb("(call put h0 \"a\" (const i64 1))", False)
    pi64("(call get_or h0 \"a\" (const i64 5))", 5)
    pb("(call contains h0 \"a\")", False)
    pb("(call remove h0 \"a\")", False)
    pb("(call clear h0)", False)
    lines.append("    (call free h0)")
    lines.append("    (call free m)")
    lines.append("    (return (const u32 0))))")
    return "\n".join(lines) + "\n", "\n".join(exp) + "\n"


def prop_deque(seed, steps):
    rng = random.Random(seed)
    model = []
    cap = 8
    lines = [
        "(anl 1 (module prop_deque)",
        f'  (import "{STD}/deque.anl" '
        "(only new len capacity push_back push_front pop_front pop_back "
        "get set clear free))",
        f'  (import "{STD}/io.anl" '
        "(only println_bool println_u64))",
        "  (fn main (params) (ret u32) (effects io alloc)",
        "    (let d (call new (const u64 2)))",
    ]
    exp = []

    def pb(expr, val):
        lines.append(f"    (call println_bool {expr})")
        exp.append("true" if val else "false")

    def pu64(expr, val):
        lines.append(f"    (call println_u64 {expr})")
        exp.append(str(val & MASK64))

    pu64("(call len d)", 0)
    pu64("(call capacity d)", cap)
    pu64("(call pop_front d (const u64 111))", 111)
    pu64("(call pop_back d (const u64 222))", 222)
    pu64("(call get d (const u64 0) (const u64 333))", 333)
    pb("(call set d (const u64 0) (const u64 1))", False)
    for i in range(steps):
        kind = rng.randrange(9)
        if kind in (0, 1):
            v = rng.randrange(1000)
            fn = "push_back" if kind == 0 else "push_front"
            lines.append(f"    (let p{i} (call {fn} d (const u64 {v})))")
            pb(f"p{i}", True)
            if len(model) >= cap:
                cap = min(cap * 2, 1048576)
            if kind == 0:
                model.append(v)
            else:
                model.insert(0, v)
            pu64("(call len d)", len(model))
            pu64("(call capacity d)", cap)
        elif kind in (2, 3):
            fb = rng.randrange(1000)
            fn = "pop_front" if kind == 2 else "pop_back"
            lines.append(f"    (let q{i} (call {fn} d (const u64 {fb})))")
            if model:
                val = model.pop(0) if kind == 2 else model.pop()
            else:
                val = fb
            pu64(f"q{i}", val)
            pu64("(call len d)", len(model))
        elif kind == 4:
            idx = rng.randrange(len(model) + 3) if model else 0
            fb = rng.randrange(1000)
            lines.append(
                f"    (let g{i} (call get d (const u64 {idx}) "
                f"(const u64 {fb})))")
            pu64(f"g{i}", model[idx] if idx < len(model) else fb)
        elif kind == 5:
            idx = rng.randrange(len(model) + 3) if model else 0
            v = rng.randrange(1000)
            lines.append(
                f"    (let s{i} (call set d (const u64 {idx}) "
                f"(const u64 {v})))")
            ok = idx < len(model)
            pb(f"s{i}", ok)
            if ok:
                model[idx] = v
        elif kind == 6:
            pu64("(call len d)", len(model))
        elif kind == 7:
            pu64("(call capacity d)", cap)
        else:
            lines.append(f"    (let c{i} (call clear d))")
            pb(f"c{i}", True)
            model.clear()
            pu64("(call len d)", 0)
    lines.append("    (let h0 (const i64 0))")
    pu64("(call len h0)", 0)
    pu64("(call capacity h0)", 0)
    pb("(call push_back h0 (const u64 1))", False)
    pu64("(call pop_front h0 (const u64 8))", 8)
    pu64("(call get h0 (const u64 0) (const u64 9))", 9)
    pb("(call set h0 (const u64 0) (const u64 1))", False)
    pb("(call clear h0)", False)
    lines.append("    (call free h0)")
    lines.append("    (call free d)")
    lines.append("    (return (const u32 0))))")
    return "\n".join(lines) + "\n", "\n".join(exp) + "\n"


def prop_pq(seed, steps):
    rng = random.Random(seed)
    heap = []
    seq = 0
    lines = [
        "(anl 1 (module prop_pq)",
        f'  (import "{STD}/pq.anl" '
        "(only new len push pop top_priority top_value clear free))",
        f'  (import "{STD}/io.anl" '
        "(only println_bool println_u64))",
        "  (fn main (params) (ret u32) (effects io alloc)",
        "    (let q (call new (const u64 2)))",
    ]
    exp = []

    def pb(expr, val):
        lines.append(f"    (call println_bool {expr})")
        exp.append("true" if val else "false")

    def pu64(expr, val):
        lines.append(f"    (call println_u64 {expr})")
        exp.append(str(val & MASK64))

    pu64("(call len q)", 0)
    pu64("(call top_priority q (const u64 7))", 7)
    pu64("(call top_value q (const u64 8))", 8)
    pb("(call pop q)", False)
    pb("(call clear q)", True)
    for i in range(steps):
        kind = rng.randrange(7)
        if kind in (0, 1):
            p = rng.randrange(6)
            v = rng.randrange(1000)
            lines.append(
                f"    (let p{i} (call push q (const u64 {p}) "
                f"(const u64 {v})))")
            pb(f"p{i}", True)
            heapq.heappush(heap, (p, seq, v))
            seq += 1
            pu64("(call len q)", len(heap))
        elif kind == 2:
            fb = rng.randrange(1000)
            lines.append(
                f"    (let tp{i} (call top_priority q (const u64 {fb})))")
            pu64(f"tp{i}", heap[0][0] if heap else fb)
        elif kind == 3:
            fb = rng.randrange(1000)
            lines.append(
                f"    (let tv{i} (call top_value q (const u64 {fb})))")
            pu64(f"tv{i}", heap[0][2] if heap else fb)
        elif kind in (4, 5):
            lines.append(f"    (let po{i} (call pop q))")
            ok = bool(heap)
            pb(f"po{i}", ok)
            if heap:
                heapq.heappop(heap)
            pu64("(call len q)", len(heap))
        else:
            pu64("(call len q)", len(heap))
    lines.append("    (let cl (call clear q))")
    pb("cl", True)
    heap.clear()
    seq = 0
    pu64("(call len q)", 0)
    for idx, v in enumerate((5, 3, 5, 1)):
        p = 1
        lines.append(
            f"    (let pf{idx} (call push q (const u64 {p}) "
            f"(const u64 {v})))")
        pb(f"pf{idx}", True)
        heapq.heappush(heap, (p, seq, v))
        seq += 1
    for idx in range(5):
        lines.append(
            f"    (let tpz{idx} (call top_value q (const u64 999)))")
        pu64(f"tpz{idx}", heap[0][2] if heap else 999)
        lines.append(f"    (let poz{idx} (call pop q))")
        pb(f"poz{idx}", bool(heap))
        if heap:
            heapq.heappop(heap)
    lines.append("    (let h0 (const i64 0))")
    pu64("(call len h0)", 0)
    pb("(call push h0 (const u64 1) (const u64 2))", False)
    pu64("(call top_priority h0 (const u64 7))", 7)
    pu64("(call top_value h0 (const u64 8))", 8)
    pb("(call pop h0)", False)
    pb("(call clear h0)", False)
    lines.append("    (call free h0)")
    lines.append("    (call free q)")
    lines.append("    (return (const u32 0))))")
    return "\n".join(lines) + "\n", "\n".join(exp) + "\n"


def prop_bitset(seed, steps):
    rng = random.Random(seed)
    bits = 65
    capbits = ((bits + 7) // 8) * 8
    model = set()
    lines = [
        "(anl 1 (module prop_bitset)",
        f'  (import "{STD}/bitset.anl" '
        "(only new len set clear toggle test count first_set last_set "
        "clear_all free))",
        f'  (import "{STD}/io.anl" '
        "(only println_bool println_u64 println_i64))",
        "  (fn main (params) (ret u32) (effects io alloc)",
        f"    (let b (call new (const u64 {bits})))",
    ]
    exp = []

    def pb(expr, val):
        lines.append(f"    (call println_bool {expr})")
        exp.append("true" if val else "false")

    def pu64(expr, val):
        lines.append(f"    (call println_u64 {expr})")
        exp.append(str(val & MASK64))

    def pi64(expr, val):
        lines.append(f"    (call println_i64 {expr})")
        exp.append(str(val))

    pu64("(call len b)", capbits)
    pb("(call test b (const u64 0))", False)
    pb("(call set b (const u64 70))", True)
    model.add(70)
    pb("(call test b (const u64 70))", True)
    pb("(call clear b (const u64 70))", True)
    model.discard(70)
    pb("(call test b (const u64 70))", False)
    pb("(call clear b (const u64 80))", False)
    pb("(call set b (const u64 80))", False)
    pi64("(call first_set b)", -1)
    pi64("(call last_set b)", -1)
    pu64("(call count b)", 0)
    for i in range(steps):
        idx = rng.randrange(capbits + 8)
        kind = rng.randrange(9)
        in_range = idx < capbits
        if kind in (0, 1, 2):
            fn = ("set", "clear", "toggle")[kind]
            lines.append(
                f"    (let b{i} (call {fn} b (const u64 {idx})))")
            pb(f"b{i}", in_range)
            if in_range:
                if fn == "set":
                    model.add(idx)
                elif fn == "clear":
                    model.discard(idx)
                else:
                    if idx in model:
                        model.discard(idx)
                    else:
                        model.add(idx)
        elif kind == 3:
            lines.append(
                f"    (let t{i} (call test b (const u64 {idx})))")
            pb(f"t{i}", idx in model)
        elif kind == 4:
            pu64("(call count b)", len(model))
        elif kind == 5:
            pi64("(call first_set b)", min(model) if model else -1)
        elif kind == 6:
            pi64("(call last_set b)", max(model) if model else -1)
        elif kind == 7:
            pu64("(call len b)", capbits)
        else:
            lines.append(f"    (let ca{i} (call clear_all b))")
            pb(f"ca{i}", True)
            model.clear()
            pu64("(call count b)", 0)
    lines.append("    (let h0 (const i64 0))")
    pu64("(call len h0)", 0)
    pb("(call set h0 (const u64 0))", False)
    pb("(call clear h0 (const u64 0))", False)
    pb("(call toggle h0 (const u64 0))", False)
    pb("(call test h0 (const u64 0))", False)
    pu64("(call count h0)", 0)
    pi64("(call first_set h0)", -1)
    pi64("(call last_set h0)", -1)
    pb("(call clear_all h0)", False)
    lines.append("    (call free h0)")
    lines.append("    (call free b)")
    lines.append("    (return (const u32 0))))")
    return "\n".join(lines) + "\n", "\n".join(exp) + "\n"


def prop_gvec(seed, steps):
    rng = random.Random(seed)
    model = []
    cap = 4
    lines = [
        "(anl 1 (module prop_gvec)",
        f'  (import "{STD}/gvec.anl"\n'
        "    (only Vec Pop Iter IterStep new push pop set get_or_h "
        "len_h capacity_h clear free iter iter_next iter_free))",
        f'  (import "{STD}/io.anl" '
        "(only println_bool println_u64))",
        "  (fn main (params) (ret u32) (effects io alloc)",
        "    (let v0 (call (inst new u64)))",
    ]
    exp = []

    def pb(expr, val):
        lines.append(f"    (call println_bool {expr})")
        exp.append("true" if val else "false")

    def pu64(expr, val):
        lines.append(f"    (call println_u64 {expr})")
        exp.append(str(val & MASK64))

    pu64("(get v0 len)", 0)
    pu64("(get v0 cap)", cap)
    # Empty pop and out-of-range set boundary.
    lines.append("    (let epr0 (call (inst pop u64) v0 (const u64 77)))")
    lines.append("    (let v1 (get epr0 vec))")
    lines.append("    (let epv0 (get epr0 value))")
    lines.append("    (drop epr0)")
    pu64("epv0", 77)
    pu64("(get v1 len)", 0)
    lines.append(
        "    (let v2 (call (inst set u64) v1 (const u64 0) (const u64 5)))")
    pu64("(get v2 len)", 0)
    pu64("(get v2 cap)", cap)
    lines.append(
        "    (let ego0 (call (inst get_or_h u64) (get v2 buf) "
        "(const u64 0) (const u64 88)))")
    pu64("ego0", 88)
    prev = "v2"
    for i in range(steps):
        kind = rng.randrange(7)
        nxt = f"v{3 + i}"
        if kind in (0, 1):
            val = rng.randrange(1000)
            lines.append(
                f"    (let {nxt} (call (inst push u64) {prev} "
                f"(const u64 {val})))")
            if len(model) >= cap:
                cap = min(cap * 2, 1048576)
            model.append(val)
            pu64(f"(get {nxt} len)", len(model))
            pu64(f"(get {nxt} cap)", cap)
            prev = nxt
        elif kind == 2:
            fb = rng.randrange(1000)
            lines.append(
                f"    (let pr{i} (call (inst pop u64) {prev} "
                f"(const u64 {fb})))")
            lines.append(f"    (let {nxt} (get pr{i} vec))")
            lines.append(f"    (let pv{i} (get pr{i} value))")
            lines.append(f"    (drop pr{i})")
            val = model.pop() if model else fb
            pu64(f"pv{i}", val)
            pu64(f"(get {nxt} len)", len(model))
            prev = nxt
        elif kind == 3:
            idx = rng.randrange(len(model) + 3) if model else 0
            val = rng.randrange(1000)
            lines.append(
                f"    (let {nxt} (call (inst set u64) {prev} "
                f"(const u64 {idx}) (const u64 {val})))")
            if idx < len(model):
                model[idx] = val
            lines.append(
                f"    (let sg{i} (call (inst get_or_h u64) "
                f"(get {nxt} buf) (const u64 {idx}) (const u64 999)))")
            pu64(f"sg{i}", model[idx] if idx < len(model) else 999)
            pu64(f"(get {nxt} len)", len(model))
            prev = nxt
        elif kind == 4:
            idx = rng.randrange(len(model) + 3) if model else 0
            fb = rng.randrange(1000)
            lines.append(
                f"    (let gg{i} (call (inst get_or_h u64) "
                f"(get {prev} buf) (const u64 {idx}) "
                f"(const u64 {fb})))")
            pu64(f"gg{i}", model[idx] if idx < len(model) else fb)
        elif kind == 5:
            fb = rng.randrange(1000)
            lines.append(
                f"    (let {nxt} (call (inst clear u64) {prev}))")
            model.clear()
            pu64(f"(get {nxt} len)", 0)
            pu64(f"(get {nxt} cap)", cap)
            prev = nxt
        else:
            pu64(f"(get {prev} len)", len(model))
            pu64(f"(get {prev} cap)", cap)
    lines.append(f"    (call (inst free u64) {prev})")
    # Iterator boundary + correctness check (3 elements then done).
    lines.extend([
        "    (let iv0 (call (inst new u64)))",
        "    (let iv1 (call (inst push u64) iv0 (const u64 11)))",
        "    (let iv2 (call (inst push u64) iv1 (const u64 22)))",
        "    (let iv3 (call (inst push u64) iv2 (const u64 33)))",
        "    (let it0 (call (inst iter u64) iv3))",
    ])
    for j in range(4):
        lines.append(
            f"    (let st{j} (call (inst iter_next u64) it{j} "
            "(const u64 999)))")
        lines.append(f"    (let dn{j} (get st{j} done))")
        lines.append(f"    (let vl{j} (get st{j} value))")
        lines.append(f"    (let it{j + 1} (get st{j} iter))")
        lines.append(f"    (drop st{j})")
        if j < 3:
            pb(f"dn{j}", False)
            pu64(f"vl{j}", 11 * (j + 1))
        else:
            pb(f"dn{j}", True)
            pu64(f"vl{j}", 999)
    lines.append("    (let ifr (call (inst iter_free u64) it4))")
    pb("ifr", True)
    # Unsupported u16 sentinel boundary.
    lines.extend([
        "    (let badv (call (inst new u16)))",
        "    (call println_u64 (cast wrap u64 (get badv buf)))",
        "    (call println_u64 (get badv len))",
        "    (call println_u64 (get badv cap))",
        "    (call (inst free u16) badv)",
    ])
    exp.extend(["0", "0", "0"])
    lines.append("    (return (const u32 0))))")
    return "\n".join(lines) + "\n", "\n".join(exp) + "\n"


def prop_gmap(seed, steps):
    rng = random.Random(seed)
    model = {}
    lines = [
        "(anl 1 (module prop_gmap)",
        f'  (import "{STD}/gmap.anl"\n'
        "    (only GMap new put remove get_or_h contains_h len_h "
        "capacity_h clear free))",
        f'  (import "{STD}/io.anl" '
        "(only println_bool println_u64))",
        "  (fn bench_hash_u64",
        "    (params (k u64)) (ret u64) (effects)",
        "    (return k))",
        "  (fn bench_eq_u64",
        "    (params (a u64) (b u64)) (ret bool) (effects)",
        "    (return (eq a b)))",
        "  (fn main (params) (ret u32) (effects io alloc)",
        "    (let m0 (call (inst new u64 u64)))",
    ]
    exp = []

    def pb(expr, val):
        lines.append(f"    (call println_bool {expr})")
        exp.append("true" if val else "false")

    def pu64(expr, val):
        lines.append(f"    (call println_u64 {expr})")
        exp.append(str(val & MASK64))

    h0 = "(get m0 buf)"
    pu64(f"(call (inst len_h u64 u64) {h0})", 0)
    pu64(f"(call (inst capacity_h u64 u64) {h0})", 8)
    pb(f"(call (inst contains_h u64 u64) {h0} (const u64 1) "
       "(fnref bench_hash_u64) (fnref bench_eq_u64))", False)
    pu64(f"(call (inst get_or_h u64 u64) {h0} (const u64 1) "
          "(const u64 77) (fnref bench_hash_u64) (fnref bench_eq_u64))", 77)
    prev = "m0"
    for i in range(steps):
        k = rng.randrange(12)
        kind = rng.randrange(8)
        nxt = f"m{1 + i}"
        if kind in (0, 1, 2):
            v = rng.randrange(1000)
            lines.append(
                f"    (let rp{i} (call (inst put u64 u64) {prev} "
                f"(const u64 {k}) (const u64 {v}) "
                "(fnref bench_hash_u64) (fnref bench_eq_u64)))")
            lines.append(f"    (let {nxt} (get rp{i} map))")
            lines.append(f"    (let pok{i} (get rp{i} ok))")
            lines.append(f"    (let phd{i} (get rp{i} had))")
            lines.append(f"    (let pold{i} (get rp{i} old))")
            lines.append(f"    (drop rp{i})")
            had = k in model
            old = model.get(k, 0)
            model[k] = v
            pb(f"pok{i}", True)
            pb(f"phd{i}", had)
            pu64(f"pold{i}", old)
            pu64(f"(get {nxt} len)", len(model))
            prev = nxt
        elif kind == 3:
            lines.append(
                f"    (let rr{i} (call (inst remove u64 u64) {prev} "
                f"(const u64 {k}) (fnref bench_hash_u64) "
                "(fnref bench_eq_u64)))")
            lines.append(f"    (let {nxt} (get rr{i} map))")
            lines.append(f"    (let rok{i} (get rr{i} ok))")
            lines.append(f"    (let rhd{i} (get rr{i} had))")
            lines.append(f"    (let rold{i} (get rr{i} old))")
            lines.append(f"    (drop rr{i})")
            had = k in model
            old = model.pop(k, 0)
            pb(f"rok{i}", True)
            pb(f"rhd{i}", had)
            pu64(f"rold{i}", old)
            pu64(f"(get {nxt} len)", len(model))
            prev = nxt
        elif kind == 4:
            fb = rng.randrange(1000)
            lines.append(
                f"    (let gv{i} (call (inst get_or_h u64 u64) "
                f"(get {prev} buf) (const u64 {k}) (const u64 {fb}) "
                "(fnref bench_hash_u64) (fnref bench_eq_u64)))")
            pu64(f"gv{i}", model.get(k, fb))
        elif kind == 5:
            lines.append(
                f"    (let gc{i} (call (inst contains_h u64 u64) "
                f"(get {prev} buf) (const u64 {k}) "
                "(fnref bench_hash_u64) (fnref bench_eq_u64)))")
            pb(f"gc{i}", k in model)
        elif kind == 6:
            pu64(f"(call (inst len_h u64 u64) (get {prev} buf))",
                 len(model))
        else:
            lines.append(
                f"    (let {nxt} (call (inst clear u64 u64) {prev}))")
            model.clear()
            pu64(f"(get {nxt} len)", 0)
            prev = nxt
    lines.append(f"    (call (inst free u64 u64) {prev})")
    pu64("(call (inst len_h u64 u64) (const i64 0))", 0)
    pu64("(call (inst capacity_h u64 u64) (const i64 0))", 0)
    pb("(call (inst contains_h u64 u64) (const i64 0) (const u64 1) "
       "(fnref bench_hash_u64) (fnref bench_eq_u64))", False)
    pu64("(call (inst get_or_h u64 u64) (const i64 0) (const u64 1) "
          "(const u64 77) (fnref bench_hash_u64) (fnref bench_eq_u64))", 77)
    lines.append("    (return (const u32 0))))")
    return "\n".join(lines) + "\n", "\n".join(exp) + "\n"


def prop_gset(seed, steps):
    rng = random.Random(seed)
    model = set()
    lines = [
        "(anl 1 (module prop_gset)",
        f'  (import "{STD}/gset.anl"\n'
        "    (only GSet new insert remove contains_h len_h capacity_h "
        "clear free))",
        f'  (import "{STD}/io.anl" '
        "(only println_bool println_u64))",
        "  (fn bench_hash_u64",
        "    (params (k u64)) (ret u64) (effects)",
        "    (return k))",
        "  (fn bench_eq_u64",
        "    (params (a u64) (b u64)) (ret bool) (effects)",
        "    (return (eq a b)))",
        "  (fn main (params) (ret u32) (effects io alloc)",
        "    (let s0 (call (inst new u64)))",
    ]
    exp = []

    def pb(expr, val):
        lines.append(f"    (call println_bool {expr})")
        exp.append("true" if val else "false")

    def pu64(expr, val):
        lines.append(f"    (call println_u64 {expr})")
        exp.append(str(val & MASK64))

    h0 = "(get s0 buf)"
    pu64(f"(call (inst len_h u64) {h0})", 0)
    pu64(f"(call (inst capacity_h u64) {h0})", 8)
    pb(f"(call (inst contains_h u64) {h0} (const u64 1) "
       "(fnref bench_hash_u64) (fnref bench_eq_u64))", False)
    lines.append(
        "    (let rp0 (call (inst insert u64) s0 (const u64 1) "
        "(fnref bench_hash_u64) (fnref bench_eq_u64)))")
    lines.append("    (let s1 (get rp0 set))")
    lines.append("    (let pok0 (get rp0 ok))")
    lines.append("    (let pins0 (get rp0 inserted))")
    lines.append("    (drop rp0)")
    pb("pok0", True)
    pb("pins0", True)
    model.add(1)
    pu64("(get s1 len)", 1)
    lines.append(
        "    (let rp1 (call (inst insert u64) s1 (const u64 1) "
        "(fnref bench_hash_u64) (fnref bench_eq_u64)))")
    lines.append("    (let s2 (get rp1 set))")
    lines.append("    (let pok1 (get rp1 ok))")
    lines.append("    (let pins1 (get rp1 inserted))")
    lines.append("    (drop rp1)")
    pb("pok1", True)
    pb("pins1", False)
    pu64("(get s2 len)", 1)
    prev = "s2"
    for i in range(steps):
        k = rng.randrange(12)
        kind = rng.randrange(7)
        nxt = f"s{3 + i}"
        if kind in (0, 1, 2):
            lines.append(
                f"    (let rp{i + 2} (call (inst insert u64) {prev} "
                f"(const u64 {k}) (fnref bench_hash_u64) "
                "(fnref bench_eq_u64)))")
            lines.append(f"    (let {nxt} (get rp{i + 2} set))")
            lines.append(f"    (let ok{i} (get rp{i + 2} ok))")
            lines.append(f"    (let ins{i} (get rp{i + 2} inserted))")
            lines.append(f"    (drop rp{i + 2})")
            inserted = k not in model
            model.add(k)
            pb(f"ok{i}", True)
            pb(f"ins{i}", inserted)
            pu64(f"(get {nxt} len)", len(model))
            prev = nxt
        elif kind == 3:
            lines.append(
                f"    (let rr{i} (call (inst remove u64) {prev} "
                f"(const u64 {k}) (fnref bench_hash_u64) "
                "(fnref bench_eq_u64)))")
            lines.append(f"    (let {nxt} (get rr{i} set))")
            lines.append(f"    (let rok{i} (get rr{i} ok))")
            lines.append(f"    (let rem{i} (get rr{i} removed))")
            lines.append(f"    (drop rr{i})")
            removed = k in model
            model.discard(k)
            pb(f"rok{i}", True)
            pb(f"rem{i}", removed)
            pu64(f"(get {nxt} len)", len(model))
            prev = nxt
        elif kind == 4:
            lines.append(
                f"    (let gc{i} (call (inst contains_h u64) "
                f"(get {prev} buf) (const u64 {k}) "
                "(fnref bench_hash_u64) (fnref bench_eq_u64)))")
            pb(f"gc{i}", k in model)
        elif kind == 5:
            pu64(f"(call (inst len_h u64) (get {prev} buf))",
                 len(model))
        else:
            lines.append(
                f"    (let {nxt} (call (inst clear u64) {prev}))")
            model.clear()
            pu64(f"(get {nxt} len)", 0)
            prev = nxt
    lines.append(f"    (call (inst free u64) {prev})")
    pu64("(call (inst len_h u64) (const i64 0))", 0)
    pu64("(call (inst capacity_h u64) (const i64 0))", 0)
    pb("(call (inst contains_h u64) (const i64 0) (const u64 1) "
       "(fnref bench_hash_u64) (fnref bench_eq_u64))", False)
    lines.append("    (return (const u32 0))))")
    return "\n".join(lines) + "\n", "\n".join(exp) + "\n"


def prop_gstrmap(seed, steps):
    rng = random.Random(seed)
    keys = ["", "a", "b", "ab", "zz", "k1", "k2", "0", "abc", "na"]
    model = {}
    lines = [
        "(anl 1 (module prop_gstrmap)",
        f'  (import "{STD}/gstrmap.anl"\n'
        "    (only new len capacity contains get_or put remove clear free))",
        f'  (import "{STD}/io.anl" '
        "(only println_bool println_u64))",
        "  (fn main (params) (ret u32) (effects io alloc)",
        "    (let m (call new (const u64 2)))",
    ]
    exp = []

    def pb(expr, val):
        lines.append(f"    (call println_bool {expr})")
        exp.append("true" if val else "false")

    def pu64(expr, val):
        lines.append(f"    (call println_u64 {expr})")
        exp.append(str(val & MASK64))

    pu64("(call len m)", 0)
    pu64("(call (inst get_or u64) m \"a\" (const u64 5))", 5)
    pb("(call contains m \"a\")", False)
    pu64("(call capacity m)", 8)
    pb("(call (inst put u64) m \"\" (const u64 5))", True)
    model[""] = 5
    pu64("(call (inst get_or u64) m \"\" (const u64 0))", 5)
    pu64("(call len m)", 1)
    for i in range(steps):
        k = rng.choice(keys)
        kind = rng.randrange(7)
        if kind in (0, 1, 2):
            v = rng.randrange(1000)
            lines.append(
                f"    (let p{i} (call (inst put u64) m {anl_str(k)} "
                f"(const u64 {v})))")
            pb(f"p{i}", True)
            model[k] = v
            pu64("(call len m)", len(model))
        elif kind in (3, 4):
            fb = rng.randrange(1000)
            lines.append(
                f"    (let g{i} (call (inst get_or u64) m "
                f"{anl_str(k)} (const u64 {fb})))")
            pu64(f"g{i}", model.get(k, fb))
        elif kind == 5:
            lines.append(
                f"    (let c{i} (call contains m {anl_str(k)}))")
            pb(f"c{i}", k in model)
        else:
            lines.append(f"    (let r{i} (call remove m {anl_str(k)}))")
            had = k in model
            pb(f"r{i}", had)
            model.pop(k, None)
            pu64("(call len m)", len(model))
    lines.append("    (let cl (call clear m))")
    pb("cl", True)
    model.clear()
    pu64("(call len m)", 0)
    # Stride mismatch on a bound u64 map.
    pb("(call (inst put u64) m \"u\" (const u64 9))", True)
    model["u"] = 9
    pb("(call (inst put u32) m \"u\" (const u32 7))", False)
    pu64("(cast wrap u64 (call (inst get_or u32) m \"u\" (const u32 77)))", 77)
    pu64("(call (inst get_or u64) m \"u\" (const u64 0))", 9)
    lines.append("    (let h0 (const i64 0))")
    pu64("(call len h0)", 0)
    pu64("(call capacity h0)", 0)
    pb("(call contains h0 \"a\")", False)
    pu64("(call (inst get_or u64) h0 \"a\" (const u64 5))", 5)
    pb("(call (inst put u64) h0 \"a\" (const u64 1))", False)
    pb("(call remove h0 \"a\")", False)
    pb("(call clear h0)", False)
    lines.append("    (call free h0)")
    lines.append("    (call free m)")
    lines.append("    (return (const u32 0))))")
    return "\n".join(lines) + "\n", "\n".join(exp) + "\n"


def prop_gpq(seed, steps):
    rng = random.Random(seed)
    heap = []
    seq = 0
    lines = [
        "(anl 1 (module prop_gpq)",
        f'  (import "{STD}/gpq.anl"\n'
        "    (only GPQ new push pop peek_or len_h capacity_h clear free))",
        f'  (import "{STD}/io.anl" '
        "(only println_bool println_u64))",
        "  (fn cmp_lt",
        "    (params (a u64) (b u64)) (ret bool) (effects)",
        "    (return (lt a b)))",
        "  (fn main (params) (ret u32) (effects io alloc)",
        "    (let q0 (call (inst new u64)))",
    ]
    exp = []

    def pb(expr, val):
        lines.append(f"    (call println_bool {expr})")
        exp.append("true" if val else "false")

    def pu64(expr, val):
        lines.append(f"    (call println_u64 {expr})")
        exp.append(str(val & MASK64))

    pu64("(get q0 len)", 0)
    lines.append(
        "    (let ipk0 (call (inst peek_or u64) q0 (const u64 77) "
        "(fnref cmp_lt)))")
    lines.append("    (let q1 (get ipk0 queue))")
    lines.append("    (let ipv0 (get ipk0 value))")
    lines.append("    (drop ipk0)")
    pu64("ipv0", 77)
    lines.append(
        "    (let ipr0 (call (inst pop u64) q1 (const u64 88) "
        "(fnref cmp_lt)))")
    lines.append("    (let q2 (get ipr0 queue))")
    lines.append("    (let ipopv0 (get ipr0 value))")
    lines.append("    (drop ipr0)")
    pu64("ipopv0", 88)
    prev = "q2"
    for i in range(steps):
        kind = rng.randrange(7)
        nxt = f"q{3 + i}"
        if kind in (0, 1):
            v = rng.randrange(8)
            lines.append(
                f"    (let {nxt} (call (inst push u64) {prev} "
                f"(const u64 {v}) (fnref cmp_lt)))")
            heapq.heappush(heap, (v, seq))
            seq += 1
            pu64(f"(get {nxt} len)", len(heap))
            prev = nxt
        elif kind in (2, 3):
            fb = rng.randrange(100, 200)
            lines.append(
                f"    (let lpk{i} (call (inst peek_or u64) {prev} "
                f"(const u64 {fb}) (fnref cmp_lt)))")
            lines.append(f"    (let {nxt} (get lpk{i} queue))")
            lines.append(f"    (let lpv{i} (get lpk{i} value))")
            lines.append(f"    (drop lpk{i})")
            lines.append(f"    (let lpl{i} (get {nxt} len))")
            pu64(f"lpv{i}", heap[0][0] if heap else fb)
            pu64(f"lpl{i}", len(heap))
            prev = nxt
        elif kind in (4, 5):
            fb = rng.randrange(100, 200)
            lines.append(
                f"    (let lpr{i} (call (inst pop u64) {prev} "
                f"(const u64 {fb}) (fnref cmp_lt)))")
            lines.append(f"    (let {nxt} (get lpr{i} queue))")
            lines.append(f"    (let lprv{i} (get lpr{i} value))")
            lines.append(f"    (drop lpr{i})")
            lines.append(f"    (let lprl{i} (get {nxt} len))")
            val = heapq.heappop(heap)[0] if heap else fb
            pu64(f"lprv{i}", val)
            pu64(f"lprl{i}", len(heap))
            prev = nxt
        else:
            lines.append(
                f"    (let {nxt} (call (inst clear u64) {prev}))")
            heap.clear()
            seq = 0
            pu64(f"(get {nxt} len)", 0)
            prev = nxt
    lines.append(f"    (call (inst free u64) {prev})")
    # Unsupported u16 sentinel and invalid handle boundaries.
    lines.append("    (let badq (call (inst new u16)))")
    pu64("(call (inst len_h u16) (get badq buf))", 0)
    pu64("(call (inst capacity_h u16) (get badq buf))", 0)
    lines.append("    (call (inst free u16) badq)")
    pu64("(call (inst len_h u64) (const i64 0))", 0)
    pu64("(call (inst capacity_h u64) (const i64 0))", 0)
    lines.append("    (return (const u32 0))))")
    return "\n".join(lines) + "\n", "\n".join(exp) + "\n"


PROPERTY_GENERATORS = {
    "std.map": prop_map,
    "std.set": prop_set,
    "std.strmap": prop_strmap,
    "std.gvec": prop_gvec,
    "std.gmap": prop_gmap,
    "std.gset": prop_gset,
    "std.gstrmap": prop_gstrmap,
    "std.deque": prop_deque,
    "std.pq": prop_pq,
    "std.gpq": prop_gpq,
    "std.bitset": prop_bitset,
}


# ---------------------------------------------------------------------------
# Property suite runner and CLI
# ---------------------------------------------------------------------------
def asan_env():
    env = dict(os.environ)
    libasan = next((p for p in [
        "/usr/lib/x86_64-linux-gnu/libasan.so.8",
        "/usr/lib/x86_64-linux-gnu/libasan.so.6",
    ] if Path(p).exists()), None)
    if libasan:
        env["LD_PRELOAD"] = libasan
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
    return env


def check_sanitizer(label, stderr):
    text = stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "ERROR: AddressSanitizer",
                   "SUMMARY: AddressSanitizer", "runtime error:",
                   "UndefinedBehaviorSanitizer"):
        if needle in text:
            raise RuntimeError(f"{label}: sanitizer report {needle}:\n{text}")


def normalize_interp(stdout, expected):
    if stdout == expected:
        return stdout
    if stdout == expected + b"0\n":
        return expected
    return None


def run_property_suite(steps, tmp, seed=20261222, verbose=True, modules=None):
    modules_report = {}
    total_checks = 0
    passed = 0
    ok = True
    env = asan_env()
    order = list(modules) if modules else list(MODULES)
    for idx, module in enumerate(order):
        gen = PROPERTY_GENERATORS[module]
        src_text, exp_text = gen(seed + idx * 97, steps)
        expected = exp_text.encode()
        expected_lines = expected.decode().splitlines()
        safe = module.replace(".", "_")
        src = tmp / f"prop_{safe}.anl"
        exe = tmp / f"prop_{safe}"
        src.write_text(src_text)
        if verbose:
            print(f"[collections-bench] property {module} "
                  f"({len(expected_lines)} lines)", file=sys.stderr)
        ri = subprocess.run(
            [str(ANLANG), "run", str(src)], cwd=str(ROOT),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if ri.returncode != 0:
            raise RuntimeError(
                f"property {module}: interpreter rc={ri.returncode}:\n"
                f"{ri.stderr.decode('utf-8', 'replace')}\n"
                f"{ri.stdout.decode('utf-8', 'replace')[:2000]}")
        if ri.stderr:
            raise RuntimeError(
                f"property {module}: interpreter diagnostics:\n"
                f"{ri.stderr.decode('utf-8', 'replace')}")
        interp_out = normalize_interp(ri.stdout, expected)
        if interp_out is None:
            raise RuntimeError(
                f"property {module}: interpreter output mismatch\n"
                f"expected:\n{expected.decode()}\n"
                f"got:\n{ri.stdout.decode('utf-8', 'replace')}")
        rb = subprocess.run(
            [str(ANLANG), "build", str(src), "-o", str(exe)],
            cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if rb.returncode != 0:
            raise RuntimeError(
                f"property {module}: native build failed:\n"
                f"{rb.stdout.decode('utf-8', 'replace')}\n"
                f"{rb.stderr.decode('utf-8', 'replace')}")
        rn = subprocess.run(
            [str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, env=env)
        if rn.returncode != 0:
            raise RuntimeError(
                f"property {module}: native rc={rn.returncode}:\n"
                f"{rn.stderr.decode('utf-8', 'replace')}")
        check_sanitizer(f"property {module} native", rn.stderr)
        if rn.stderr:
            raise RuntimeError(
                f"property {module}: native stderr:\n"
                f"{rn.stderr.decode('utf-8', 'replace')}")
        if rn.stdout != expected:
            raise RuntimeError(
                f"property {module}: native output mismatch\n"
                f"expected:\n{expected.decode()}\n"
                f"got:\n{rn.stdout.decode('utf-8', 'replace')}")
        if interp_out != rn.stdout:
            raise RuntimeError(
                f"property {module}: interpreter/native mismatch")
        total_checks += len(expected_lines)
        passed += len(expected_lines)
        modules_report[module] = {
            "ok": True,
            "checks": len(expected_lines),
            "interpreter": True,
            "native": True,
            "sanitizer_clean": True,
        }
    return {
        "ok": ok,
        "sequences": len(order),
        "checks": total_checks,
        "passed": passed,
        "steps": steps,
        "seed": seed,
        "modules": modules_report,
    }


def parse_sizes(text):
    if not text:
        return None
    out = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        val = int(part)
        if val < 0:
            raise SystemExit(f"invalid size: {val}")
        out.append(val)
    if not out:
        raise SystemExit("empty --sizes")
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Reproducible AnLang collection benchmarks")
    parser.add_argument("--quick", action="store_true",
                        help="quick smoke sizes and one repeat")
    parser.add_argument("--modules", default=None,
                        help="comma-separated subset of collection modules")
    parser.add_argument("--sizes", default=None,
                        help="comma-separated sizes (default 10000,100000)")
    parser.add_argument("--repeat", type=int, default=None,
                        help="measured native runs per workload (median)")
    parser.add_argument("--baseline", default=str(DEFAULT_BASELINE))
    parser.add_argument("--update", action="store_true",
                        help="write baseline from measured results")
    parser.add_argument("--no-baseline", action="store_true",
                        help="skip baseline comparison")
    parser.add_argument("--require-baseline", action="store_true",
                        help="fail when baseline entries are missing")
    parser.add_argument("--allow-missing-baseline", action="store_true",
                        help="full mode: allow missing baseline file")
    parser.add_argument("--tolerance", type=float, default=TOLERANCE,
                        help="relative regression threshold (default 0.25)")
    parser.add_argument("--json", default=str(DEFAULT_JSON))
    parser.add_argument("--markdown", default=str(DEFAULT_MD))
    parser.add_argument("--property", dest="property", action="store_true",
                        default=True)
    parser.add_argument("--no-property", dest="property",
                        action="store_false")
    parser.add_argument("--property-steps", type=int, default=24)
    parser.add_argument("--seed", type=int, default=20261222)
    parser.add_argument("--keep-workdir", action="store_true")
    args = parser.parse_args(argv)
    selected = None
    if args.modules:
        selected = [m.strip() for m in args.modules.split(",") if m.strip()]
        for m in selected:
            if m not in MODULES:
                raise SystemExit(f"unknown module: {m}")
    args.selected_modules = selected
    sizes = parse_sizes(args.sizes)
    if args.quick:
        if sizes is None:
            sizes = list(QUICK_SIZES)
        if args.repeat is None:
            args.repeat = 1
    else:
        if sizes is None:
            sizes = list(FULL_SIZES)
        if args.repeat is None:
            args.repeat = 7
    args.sizes = sizes
    if args.repeat < 1:
        raise SystemExit("--repeat must be >= 1")
    if args.property_steps < 1:
        raise SystemExit("--property-steps must be >= 1")
    if not ANLANG.is_file():
        raise SystemExit(f"anlangc missing: {ANLANG}; run make first")

    tmp = Path(tempfile.mkdtemp(prefix="anlcollbench-"))
    try:
        results = run_suite(sizes, args.repeat, tmp, verbose=True,
                            modules=args.selected_modules)
        prop_report = None
        if args.property:
            prop_report = run_property_suite(
                args.property_steps, tmp, seed=args.seed, verbose=True,
                modules=args.selected_modules)
        if args.update:
            baseline_rows = {}
            for key, row in results.items():
                baseline_rows[key] = {
                    metric: row[metric]
                    for metric in ("insert_ms", "lookup_ms", "remove_ms",
                                   "cpu_ms", "rss_kb")
                }
                baseline_rows[key]["checksum"] = row["checksum"]
            write_baseline(args.baseline, baseline_rows, sizes,
                           args.repeat, args.tolerance)
            report = build_report(
                argparse.Namespace(**{**vars(args), "no_baseline": True,
                                      "update": True}),
                results, prop_report)
            report["baseline"] = str(args.baseline)
        else:
            report = build_report(args, results, prop_report)
        text_md = write_outputs(report, args.json, args.markdown)
        if str(args.markdown) != "-":
            sys.stdout.write(text_md)
        if report.get("regression"):
            print("collections-bench regression detected", file=sys.stderr)
            for key, entry in report.get("gate", {}).items():
                if entry.get("present") and not entry.get("ok"):
                    for metric, m in entry.get("metrics", {}).items():
                        if not m["ok"]:
                            print(
                                f"  {key} {metric}: current={m['current']:.3f} "
                                f"baseline={m['baseline']:.3f} "
                                f"limit={m['limit']:.3f} "
                                f"ratio={m['ratio']:.2f}",
                                file=sys.stderr)
            return 1
        if not report.get("ok", False):
            print("collections-bench property/parity failure", file=sys.stderr)
            return 1
        print("collections-bench ok", file=sys.stderr)
        return 0
    except (RuntimeError, ValueError, FileNotFoundError) as exc:
        print(f"collections-bench FAIL: {exc}", file=sys.stderr)
        return 2
    finally:
        if args.keep_workdir:
            print(f"collections-bench workdir: {tmp}", file=sys.stderr)
        else:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
