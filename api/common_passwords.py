"""Passwords people choose first. Checked after stripping digits and symbols from the ends."""

# Base words: a password that is one of these plus digits or symbols is refused.
COMMON_BASES = frozenset(
    """password passw0rd passwd pass letmein welcome admin administrator root qwerty qwertyuiop
    asdfgh asdfghjkl zxcvbnm abc abcdef abcdefgh iloveyou monkey dragon master login princess
    sunshine football baseball superman batman shadow trustno1 changeme default secret test
    testing guest user hello hello123 freedom whatever starwars summer winter spring autumn
    google facebook twitter linkedin microsoft apple amazon azure company genzeon retriv
    knowledge computer internet security access mustang michael jennifer jordan charlie
    letmein1 welcome1 passw0rd1 p4ssw0rd p@ssw0rd p@ssword""".split()
)

KEYBOARD_RUNS = ("qwertyuiop", "asdfghjkl", "zxcvbnm", "1234567890", "0987654321", "abcdefghijkl")
