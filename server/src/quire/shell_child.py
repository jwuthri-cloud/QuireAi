"""The child process of a terminal: takes the terminal as its controlling terminal, then becomes the shell.

The server starts this file in a new session with the terminal as stdin, stdout and stderr. A shell needs
the terminal to be its controlling terminal for job control (Ctrl+C, Ctrl+Z, fg). Doing that here, in a
fresh single-threaded process, means the multi-threaded server never has to fork Python code.

Usage: python shell_child.py <shell> [arguments]
"""

import fcntl
import os
import sys
import termios

fcntl.ioctl(0, termios.TIOCSCTTY, 0)
os.execvp(sys.argv[1], sys.argv[1:])
