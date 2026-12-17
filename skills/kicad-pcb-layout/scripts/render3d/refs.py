"""Which names are part references, and which parts are connectors, switches and the like.

Shared by prepare.py, bbox.py, pegs.py, fit.py and render.py so that they agree.

A KiCad reference is an upper-case letter, then upper-case letters, digits or underscores, ending in a digit:
R12, U3, J_PWR1, J_CFD_OUT1, U_AND1, ULDO5P1, SW_BOOT1. The board's own nodes in the GLB (PCB, Board, F_Cu, B_Cu,
F_SilkS, cfd_copper, "=>[0:1:1:85]", ...) do not fit that pattern.

The class of a reference is its leading letters (J_PWR1 -> J, SW_BOOT1 -> SW, FB501 -> FB). Connectors, power
jacks, switches, batteries, fuses, relays and crystals (J, P, CN, SW, BT, F, K, X, Y) have no standard package:
their model must be the part's own (prepare.py) and an edge connector must face the right way (fit.py).
"""
import re

REF = re.compile(r'[A-Z][A-Z0-9_]*[0-9]')
ELECTROMECH = frozenset(('J', 'P', 'CN', 'SW', 'BT', 'F', 'K', 'X', 'Y'))


def is_ref(name):
    return REF.fullmatch(name) is not None


def ref_class(ref):
    return re.match(r'[A-Z]*', ref).group()


def is_electromech(ref):
    return is_ref(ref) and ref_class(ref) in ELECTROMECH
