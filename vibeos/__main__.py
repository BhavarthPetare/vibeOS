"""Usage: python -m vibeos "free port 9999" """
import sys

from .agent import run

question = " ".join(sys.argv[1:]) or "How much RAM is free?"
print(f"> {question}\n(waiting for model...)")
print("\nvibeOS:", run(question))
