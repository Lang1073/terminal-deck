# -*- coding: utf-8 -*-
"""Portable tool-path resolution for the Terminal Deck.

Lookup order:
  1. environment override (TERMINAL_DECK_ADB / _NODE / _NCM_JS / _PRESENTMON)
  2. package-local tools / bin directories next to pc/
  3. workspace-level tools directory (for running straight from a source checkout)
  4. PATH lookup (for adb / node)

Resolvers return the package-local path when nothing exists; callers surface a
normal "not found" error or fall back to PATH.
"""
import os
import shutil

PC_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.dirname(PC_DIR)          # package root (terminal_deck)
TOOLS_DIR = os.path.join(BASE_DIR, "tools")
WORKSPACE_TOOLS = os.path.join(os.path.dirname(BASE_DIR), "tools")
BIN_DIR = os.path.join(PC_DIR, "bin")


def _env(name):
    v = os.environ.get(name)
    return v.strip() if v else None


def first_existing(paths):
    for p in paths:
        if p and os.path.isfile(p):
            return p
    return None


def find_adb():
    cands = [
        _env("TERMINAL_DECK_ADB"),
        os.path.join(TOOLS_DIR, "platform-tools", "adb.exe"),
        os.path.join(TOOLS_DIR, "adb.exe"),
        os.path.join(WORKSPACE_TOOLS, "platform-tools", "adb.exe"),
        os.path.join(PC_DIR, "tools", "adb.exe"),
    ]
    return first_existing(cands) or shutil.which("adb") or os.path.join(TOOLS_DIR, "platform-tools", "adb.exe")


def find_node():
    cands = [
        _env("TERMINAL_DECK_NODE"),
        os.path.join(TOOLS_DIR, "node.exe"),
        os.path.join(TOOLS_DIR, "node", "node.exe"),
        os.path.join(WORKSPACE_TOOLS, "node.exe"),
        os.path.join(PC_DIR, "tools", "node.exe"),
    ]
    return first_existing(cands) or shutil.which("node") or os.path.join(TOOLS_DIR, "node.exe")


def find_ncm_js():
    cands = [
        _env("TERMINAL_DECK_NCM_JS"),
        os.path.join(TOOLS_DIR, "ncm.js"),
        os.path.join(WORKSPACE_TOOLS, "ncm.js"),
        os.path.join(PC_DIR, "tools", "ncm.js"),
    ]
    return first_existing(cands) or os.path.join(TOOLS_DIR, "ncm.js")


def find_presentmon():
    default = os.path.join(BIN_DIR, "PresentMon.exe")
    return first_existing([_env("TERMINAL_DECK_PRESENTMON"), default]) or default
