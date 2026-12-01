from board_item_marker import marker_regexes, render_marker

NAME = "wing-commander-example"
NAME_RE, NAME_OPEN_RE = marker_regexes(NAME)
REVIEW_OPENING = "<!-- review-until-clean pass N -->"


def marker(payload):
    return render_marker(NAME, payload)


def not_converging(n):
    return "<!-- wing-commander-not-converging: round={0} -->".format(n)
