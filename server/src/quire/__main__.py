"""`python -m quire`: the same as the `quire` command.

`strip` is picked out first, so that Git's clean filter, which runs it for each notebook, does not load
the server and the agents.
"""

import sys

if sys.argv[1:] == ["strip"]:
    from .doc.strip import main
else:
    from .cli import main

main()
