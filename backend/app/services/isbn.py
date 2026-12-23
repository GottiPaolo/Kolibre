"""
La conversione da ISBN-10 a ISBN-13, in un posto solo (voce Q45.6,
09/12/2026).

Prima esisteva in due copie, in `opf_writer._isbn13` e in
`metadata_scraper._isbn13`. Le due funzioni restano, perche' ciascuna
decide a modo suo che cosa e' un ISBN valido: `opf_writer` e' piu' severa
(scrive nei file: vuole un ISBN-13 che inizi con 978 o 979, e non accetta
testo davanti al numero), `metadata_scraper` confronta e basta. Comune e'
solo il calcolo, che e' questo.
"""


def da_10_a_13(isbn10: str) -> str:
    """L'ISBN-13 di un ISBN-10 gia' valido e ripulito (nove cifre piu' la
    cifra di controllo, che qui si ignora): «978» + le prime nove cifre +
    una cifra di controllo nuova, come fa l'agenzia ISBN. Cosi' 8804620811
    diventa 9788804620815."""
    base = "978" + isbn10[:9]
    somma = sum(int(c) * (1 if i % 2 == 0 else 3) for i, c in enumerate(base))
    return base + str((10 - somma % 10) % 10)


def da_13_a_10(isbn13: str):
    """L'ISBN-10 di un ISBN-13 gia' valido e ripulito, o None: esiste solo
    per i 13 che iniziano con «978» (i «979» sono nati dopo il 2007 e un 10
    non l'hanno mai avuto). Le nove cifre dopo il «978» + la cifra di
    controllo dell'ISBN-10 (modulo 11, «X» per il 10). Serve alle fonti che
    non convertono da sole, come il catalogo SBN: si chiede con le due
    forme (metadati M0, 22/12/2026)."""
    if len(isbn13) != 13 or not isbn13.startswith("978"):
        return None
    base = isbn13[3:12]
    resto = sum((10 - i) * int(c) for i, c in enumerate(base)) % 11
    controllo = (11 - resto) % 11
    return base + ("X" if controllo == 10 else str(controllo))
