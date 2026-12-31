"""Seeded, stratified offsets that force the shifted window in interior blocks."""
from random import Random


def location(rep):
    rng=Random(2026+rep)
    return (1+rep%6)*(8<<20)+(5<<20)+int(rng.random()*((3<<20)-1))
