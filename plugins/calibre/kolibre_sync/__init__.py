#!/usr/bin/env python
# -*- coding: utf-8 -*-
#
# Kolibre — Calibre Desktop plugin.
# Copyright (C) 2026 Paolo Gotti. GNU AGPL-3.0-or-later; see the LICENSE and
# NOTICE files next to this one: the server adds them to the download zip,
# because whoever installs a plugin gets the zip and not the repository.
"""
Kolibre Sync — Calibre Desktop plugin.

This top-level module is intentionally metadata-only and MUST NOT import Qt
(directly or transitively): Calibre's zip plugin loader instantiates
InterfaceActionBase subclasses to read their name/version/description before
the GUI (and therefore Qt) is necessarily ready — see
calibre/customize/zipplugin.py's _locate_code() and
calibre/gui2/init.py's plugin-loading sequence. The real, Qt-dependent
InterfaceAction implementation lives in action.py and is loaded lazily via
`actual_plugin` below, exactly like every built-in Calibre action (see
calibre/customize/builtins.py, e.g. `ActionAdd.actual_plugin =
'calibre.gui2.actions.add:AddAction'`).
"""

from calibre.customize import InterfaceActionBase

from .lingua import t


class KolibreSyncPlugin(InterfaceActionBase):
    name = 'Kolibre Sync'
    description = t('calibre.plugin.description')
    supported_platforms = ['windows', 'osx', 'linux']
    author = 'Kolibre'
    # 2.0.0 e non 1.4.0: sono sparite delle funzioni, non ne sono arrivate.
    # L'accoppiamento fra libreria locale e libreria del server, con tutto il
    # confronto bidirezionale che ne dipendeva, non esiste piu'.
    #
    # 2.1.0: «Invia a Kolibre ed elimina da qui». Il numero va alzato ANCHE
    # per questo: il server legge la versione da questo file per rispondere
    # «c'e' qualcosa di nuovo?», quindi senza un numero diverso chi ha gia' il
    # plugin installato non saprebbe mai che c'e'.
    #
    # 2.1.1 (20/11/2026): descrizione e tooltip non parlano piu' di
    # «sincronizzare» — la sync con Calibre e' deprecata dal 14/11, il plugin
    # manda. Solo testo, ma e' il testo con cui il plugin si presenta: senza
    # il numero nuovo, chi ce l'ha installato resterebbe con quello vecchio.
    # 2.2.0 (23/11/2026): si caricano anche i libri SOLO-RECORD, senza
    # formati — l'inventario di una libreria fisica fatto in Calibre
    # («Aggiungi libro vuoto», «Add from ISBN») arriva sul server com'e'.
    # 2.4.0 (23/11/2026 sera): i formati scartati vengono DETTI, non taciuti.
    # 2.5.0 (03/12/2026, Kolibre 2.0): libri per id, senza ?library=; via il
    # caricamento dell'indice del testo.
    # 2.5.1 (03/12/2026): ogni richiesta dichiara X-Kolibre-Plugin:
    # calibre/<versione>.
    # 2.6.0 (12/12/2026, tappa 4 del piano API): il plugin parla solo con le
    # rotte /api/v1 (accesso, token, biblioteche, colonne, manifesto a
    # pagine, scaricare e caricare libri, indice del testo, aggiornamento) e
    # legge i messaggi d'errore dalla busta di v1 (`error.message`). Per chi
    # lo usa non cambia niente: e' il protocollo, non le funzioni. Le rotte
    # vecchie restano sul server per chi ha ancora la 2.5.1.
    # 2.6.1 (13/12/2026): la finestra di avanzamento regge piu' chiamate di
    # set_finished. Lo scarico la chiamava due volte e la seconda si
    # rompeva: i libri arrivavano, ma il registro scriveva un falso errore
    # d'importazione e il riepilogo di piu' biblioteche le contava male.
    # 2.7.0 (14/12/2026, piano della sicurezza, Q71): un solo indirizzo, quello
    # intero del backend. Le impostazioni avevano tre caselle (IP, porta del
    # backend, porta del frontend) ricomposte come http://host:porta, e un
    # indirizzo https senza porta non si poteva scrivere. Chi si aggiorna
    # tiene indirizzo e token; l'indirizzo del frontend lo dice il backend.
    # 2.7.1 (14/12/2026): cambiare solo l'indirizzo non chiede di rifare
    # l'accesso, e il token parte solo verso lo stesso server: prima si
    # confronta, senza token, il numero dell'installazione.
    # 2.8.0 (15/12/2026, Q90): niente piu' nome e password. Il plugin si
    # collega con lo zip preconfigurato (che porta il token), oppure con un
    # codice d'invito o un token fatto a mano. Chi e' gia' collegato non vede
    # niente; una sessione vecchia scaduta chiede il codice.
    version = (2, 8, 0)
    minimum_calibre_version = (5, 0, 0)

    # module:ClassName resolved lazily by load_actual_plugin(gui) — see
    # InterfaceActionBase.load_actual_plugin in calibre/customize/__init__.py.
    actual_plugin = 'calibre_plugins.kolibre_sync.action:KolibreSyncAction'

    def is_customizable(self):
        # Configuration (server address, nome/cognome) lives in the plugin's
        # own dialog (gear icon), not in Calibre's generic "Customize plugin"
        # text box — a JSONConfig-backed settings dialog is a much better fit
        # for multiple structured fields than the single free-text string
        # Calibre's built-in customization mechanism offers.
        return False
