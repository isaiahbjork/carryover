"""Comparing people's names the way a careful person would: nicknames count, typos count, two different real names
don't.

The nickname table is the common English one (Bill for William, Peggy for Margaret). A nickname that isn't in it
scores as a different first name, which sends the pair to review rather than merging it.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Literal

from rapidfuzz.distance import DamerauLevenshtein, JaroWinkler

from carryover.transforms import fold

_GROUPS = """
william: bill billy will willie wil liam | robert: bob bobby rob robbie bert | richard: rick ricky rich richie dick
james: jim jimmy jamie | john: jack johnny | jonathan: jon jonny | michael: mike mikey mick | christopher: chris kit topher
christine: chris chrissy tina | christina: chris chrissy tina | elizabeth: liz lizzy beth betsy betty eliza libby
katherine: kate kathy katie kat kit kay | catherine: kate cathy katie cat kay | kathryn: kate kathy katie kay
margaret: maggie meg peggy marge greta | patricia: pat patty trish tricia | patrick: pat paddy | thomas: tom tommy
daniel: dan danny | david: dave davey | joseph: joe joey | samuel: sam sammy | samantha: sam sammy | matthew: matt matty
nicholas: nick nicky | anthony: tony | steven: steve stevie | stephen: steve stevie | andrew: andy drew | benjamin: ben benny
gregory: greg | jeffrey: jeff | kimberly: kim | susan: sue susie | edward: ed eddie ted ned | timothy: tim timmy
kenneth: ken kenny | ronald: ron ronnie | donald: don donnie | lawrence: larry | victoria: vicky vicki tori
deborah: deb debbie | pamela: pam | zachary: zach zack | raymond: ray | gerald: gerry jerry | douglas: doug
abigail: abby abbie | jacqueline: jackie | alexander: alex al xander | alexandra: alex lexi | jennifer: jen jenny
rebecca: becky becca | joshua: josh | jacob: jake | nathan: nate | nathaniel: nate nat | charles: charlie chuck chas
frederick: fred freddie | albert: al bert | alfred: alf al | cynthia: cindy | dorothy: dot dottie | judith: judy
theresa: terry tess | teresa: terry tess | frances: fran | francis: frank | philip: phil | phillip: phil | peter: pete
harold: harry hal | henry: hank harry | walter: walt | eugene: gene | leonard: leo len lenny | louis: lou | vincent: vince
russell: russ | randall: randy | bradley: brad | gabriel: gabe | isabella: bella izzy | olivia: liv | emily: em
amanda: mandy | melissa: missy mel | stephanie: steph | jessica: jess jessie | madison: maddie | natalie: nat
danielle: dani | nicole: nikki | javier: javi | francisco: paco | dmitri: dima | santiago: santi | ernest: ernie
mitchell: mitch | timothea: thea | augustine: gus | gustavo: gus | valentina: vale | ekaterina: katya | ivan: vanya
"""

NICKNAMES: dict[str, set[str]] = {}
for group in re.split(r"\s*[|\n]\s*", _GROUPS.strip()):
    if not group:
        continue
    formal, _, nicks = group.partition(":")
    for n in [formal.strip(), *nicks.split()]:
        NICKNAMES.setdefault(n, set()).add(formal.strip())

# Given names common enough that a one-letter difference between two of them means two people, not a typo
# (Mary and Mark, Dana and Diana). Everything in the nickname table counts too.
_COMMON = """
mary mark marc maria marie mario marta martha martin marty dana diana diane dian dean deanna joan john joanna jon
jose josie rosa rose ross ana anna anne ann annie eric erica erik erin aaron karen karin kara kari carl carla carlo
carol carole caryl carrie cara lisa liza lise luis luisa louise lucas lucia lucy luke paul paula paulo pauline
sara sarah tara tom tony toni jean jane janet janice jana janie dan dana dani jan ian ivan iris kim kit kyle kylie
lee leo leon leona lena lina linda lynn lyn mia mila milo nina nino noah nora norma omar oscar owen sean sian
evan ewan ella elle ellen ellie emma emmy amy amir amira ava eva eve ivy leah lea liam lili lily neil nell nick nico
ryan rian ron rob tim tina toby tori troy wade will wei mei minh linh duc thanh jin hana sung arjun divya rohan
kavya sanjay neha dmitri olga katya lars ingrid sven astrid niamh siobhan declan aoife kenji akiko raj sunita
tomasz agnieszka piotr zofia priya aisha fatima chidi ngozi kwame amara mateo camila diego andres sofia elena
carmen miguel hiroshi yuki aarav ananya mohammed
"""
KNOWN: set[str] = set(_COMMON.split()) | set(NICKNAMES)


def first_key(s: str) -> str:
    return re.sub(r"[^a-z]", "", fold(s))


def canon(first: str) -> set[str]:
    """The formal names a first name may stand for: 'bill' -> {'william'}, 'chris' -> {'christopher', ...}."""
    k = first_key(first)
    return NICKNAMES.get(k, {k}) if k else set()


FirstMatch = Literal["same", "nickname", "typo", "initial", "different", "missing"]


@lru_cache(maxsize=200_000)
def compare_first(a: str, b: str) -> FirstMatch:
    ka, kb = first_key(a), first_key(b)
    if not ka or not kb:
        return "missing"
    if ka == kb:
        return "same"
    if canon(ka) & canon(kb):
        return "nickname"
    if len(ka) == 1 or len(kb) == 1:
        return "initial" if ka[0] == kb[0] else "different"
    if ka in KNOWN and kb in KNOWN:
        return "different"  # two real names a letter apart are two people
    if min(len(ka), len(kb)) >= 4 and DamerauLevenshtein.distance(ka, kb) <= 1:
        return "typo"
    if JaroWinkler.similarity(ka, kb) >= 0.93:
        return "typo"
    return "different"


def last_key(s: str) -> str:
    return re.sub(r"[^a-z]", "", fold(s))


LastMatch = Literal["same", "typo", "different", "missing"]


@lru_cache(maxsize=200_000)
def compare_last(a: str, b: str) -> LastMatch:
    ka, kb = last_key(a), last_key(b)
    if not ka or not kb:
        return "missing"
    if ka == kb:
        return "same"
    if min(len(ka), len(kb)) >= 4 and DamerauLevenshtein.distance(ka, kb) <= 1:
        return "typo"
    if JaroWinkler.similarity(ka, kb) >= 0.94:
        return "typo"
    return "different"
