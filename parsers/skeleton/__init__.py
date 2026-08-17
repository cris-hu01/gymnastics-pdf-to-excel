"""Parser skeletons — config-driven shared logic.

Each module exposes parse(pdf_path, page_nums, event_name, gender=None, config=None)
accepting an optional config from parsers.configs to override column order, value
columns, session filter, etc.
"""
