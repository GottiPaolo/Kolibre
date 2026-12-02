"""
Il catalogo di Kolibre 2.0: i libri in app.db, non piu' nei metadata.db di
Calibre (piano tecnico della 2.0, strada b1, sezione 4).

- `models`: le tabelle;
- `import_calibre`: la migrazione 24, che porta i metadata.db nel catalogo,
  e la verifica che confronta libro per libro.

In F1 il catalogo esiste ma nessuno lo legge: la 1.7 continua a lavorare
sui metadata.db. Il passaggio avviene in F2, «dietro la stessa porta».
"""
