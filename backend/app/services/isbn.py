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
