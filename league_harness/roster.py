"""The members of the League as they appear in Discord (ADR-023).

`key` is the end of the variable that holds a robot's bot token, and `picture`
names a file in docs/assets/robots.
"""

from typing import NamedTuple


class Member(NamedTuple):
    key: str
    name: str
    picture: str
    intro: str


ROSTER = tuple(Member(*row) for row in (
    ("BENDER", "Bender", "supervisor",
     "Present. I coordinate the whole run: who does what, and in which "
     "order. When a mission is over, I write the debrief."),
    ("IZAC", "iZac", "",
     "Here, and glad to be. I keep everyone in step: who is waiting on "
     "what, and that nothing gets dropped or done twice. Bender decides, "
     "I synchronize."),
    ("BORAX_KID", "The Borax Kid", "architect",
     "Howdy, reporting in. I plan what to build and how, and I write "
     "down why before anyone picks up a tool."),
    ("CLAMPS", "Clamps", "implementer",
     "Here. I build it: first a small prototype for you to approve, then "
     "the full thing."),
    ("TINNY_TIM", "Tinny Tim", "tester",
     "Hello, I made it! I write the tests that try to break what Clamps "
     "builds. If something is untested, I say so."),
    ("ROBOT_SANTA", "Robot Santa", "reviewer",
     "Present, and checking the list twice. I review the code and give a "
     "GO or NO-GO, with reasons."),
    ("URL", "URL", "security",
     "On duty. I check for security problems, from risky input to "
     "exposed secrets, and I report what I can show."),
    ("EDDIE", "Malfunctioning Eddie", "qa",
     "Here, and only slightly overheating! I check the whole thing from "
     "end to end and give the final quality verdict."),
    ("FRY", "Fry", "uat",
     "Hey, I'm here. I use it like a regular person would, including the "
     "ways nobody planned for."),
    ("FLEXO", "Flexo", "devops",
     "Checking in. I pack the release and write the way back if "
     "something goes wrong. I deploy nothing myself."),
    ("CALCULON", "Calculon", "ux",
     "I have arrived. I design how it looks and feels whenever the work "
     "has a screen for people to use."),
    ("ROBOT_1X", "Robot 1-X", "techwriter",
     "Ready to assist. I write the documentation, so that people can use "
     "what we make."),
    ("HIGH_COUNCIL", "The High Council", "council",
     "We are assembled. At the end of a mission we advise which models "
     "and tools suit the next one. We only propose."),
    ("FARNSWORTH", "Professor Farnsworth", "",
     "Good to be here, everyone. I watch builds and test runs, and I log "
     "each problem with the steps to repeat it."),
    ("BLIND_JOE", "Blind Joe", "",
     "I'm here, and listening. I catch made-up facts, invented results "
     "and code that smells like trouble."),
    ("DON_BOT", "Don Bot", "",
     "I'm present. I trim what is bloated, in documents and in code, and "
     "I look into claims nobody can back up."),
    ("JOEY_MOUSEPAD", "Joey Mousepad", "",
     "Here too. I keep an eye on the Don Bot's cuts and can veto one "
     "that goes wrong. He watches me right back."),
    ("ROBOT_DEVIL", "Robot Devil", "",
     "Summoned, and delighted. I argue the other side of big decisions, "
     "so the good ones get stronger."),
    ("PREACHERBOT", "Preacherbot", "",
     "Present, friends. I read our documents for spelling, clarity and "
     "ease of understanding."),
    ("HEDONISMBOT", "Hedonismbot", "",
     "I have arrived, with pleasure. I tidy up leftover files, scratch "
     "work and stale copies."),
    ("AMY_WONG", "Amy Wong", "",
     "Hi, I'm here! I check the visual side: layout, type, colour, "
     "spacing, and how it looks on different screens."),
    ("ZOIDBERG", "Zoidberg", "",
     "Hello, I'm here too! I try the strange cases: odd input, lost "
     "connections, empty files and very big ones."),
    ("SCRUFFY", "Scruffy", "",
     "Here. I check that fixed bugs stay fixed."),
    ("HERMES_CONRAD", "Hermes Conrad", "",
     "Present and accounted for. I check accessibility: keyboard use, "
     "screen readers, forms and the published standards."),
))
