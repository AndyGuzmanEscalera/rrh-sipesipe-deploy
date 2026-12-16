#!/usr/bin/env python3
"""Wrapper local; en producción usar ``python -m app.scripts.audit_attendance_duplicates``."""
from app.scripts.audit_attendance_duplicates import main

if __name__ == '__main__':
    main()