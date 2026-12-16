#!/usr/bin/env python3
"""Wrapper local; en producción usar ``python -m app.scripts.deduplicate_attendance_marks``."""
from app.scripts.deduplicate_attendance_marks import main

if __name__ == '__main__':
    main()