import json

NAME = "wing-commander-example"


def marker(payload):
    return "<!-- {0}: {1} -->".format(NAME, json.dumps(payload, sort_keys=True))
