from datetime import date

SLOGANS = [
    "War is peace",
    "Freedom is slavery",
    "Ignorance is strength",
    "Big Brother is watching you",
    "Who controls the past controls the future",
    "Who controls the present controls the past",
    "2 + 2 = 5",
    "We have always been at war with Eastasia",
    "Thoughtcrime does not entail death; thoughtcrime is death",
    "Doubleplusgood reading ahead",
]


def slogan_for(day: date) -> str:
    return SLOGANS[day.timetuple().tm_yday % len(SLOGANS)]
