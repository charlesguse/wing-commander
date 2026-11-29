import re

NAME = "wing-commander-example"
NAME_RE = re.compile(r"<!--\s*" + re.escape(NAME) + r":\s*(\{.*?\})\s*-->", re.DOTALL)
