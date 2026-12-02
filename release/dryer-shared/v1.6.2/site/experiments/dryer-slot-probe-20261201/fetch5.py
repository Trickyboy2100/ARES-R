"""Compatibility entry; all actions live in dryer_actions.py."""
from dryer_actions import *
from dryer_slot import main as run

def main():
    run("F", 5)

if __name__ == "__main__":
    main()
