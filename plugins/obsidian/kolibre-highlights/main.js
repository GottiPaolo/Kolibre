'use strict';
// Kolibre — Obsidian plugin.
// Copyright (C) 2026 Paolo Gotti. GNU AGPL-3.0-or-later; see the LICENSE and
// NOTICE files next to this one: the server adds them to the download zip,
// because whoever installs a plugin gets the zip and not the repository.

var obsidian = require('obsidian');
// Node, non WebCrypto: `crypto.subtle.digest` e' asincrono, e l'impronta
// serve dentro funzioni che compongono testo e devono restare sincrone
// (formatHighlightBlock e' chiamata dentro una map). Modulo di sistema,
// quindi Obsidian lo risolve — a differenza di un percorso relativo, vedi
// il commento sulla lingua qui sotto. Il plugin e' `isDesktopOnly`.
var nodeCrypto = require('crypto');
// ── Lingua ────────────────────────────────────────────────────────────────
//
// Le traduzioni di tutto il testo che questo plugin fa vedere: la scheda
// delle impostazioni, le finestre, i comandi, gli avvisi, **e le etichette
// che il plugin stesso scrive dentro le note generate** ("Evidenziazione",
// "Nota:", i marchietti della provenienza, il titolo di ripiego "Senza
// capitolo").
//
// NON e' l'i18n di Obsidian (che per i plugin non ha un'API pubblica
// stabile): segue la lingua dell'account Kolibre, che e' indipendente dalla
// lingua in cui Obsidian e' impostato — come ogni altra faccia di Kolibre
// (interfaccia web, altri due plugin).
//
// **Perche' sta qui dentro e non in un file suo.** Ci ha provato, in
// `kolibre_lingua.js`, preso con `require('./kolibre_lingua.js')`: il
// 05/11/2026 Obsidian ha rifiutato il plugin con
//
//     Plugin failure: kolibre-highlights
//     Error: Cannot find module './kolibre_lingua.js'
//     Require stack:
//     - electron/js2c/renderer_init
//
// Obsidian non carica `main.js` come lo caricherebbe Node: ne legge il testo
// dal vault e lo valuta a mano, passando alla funzione valutata un `require`
// suo. Quel modulo non ha un file di nascita, quindi `./` non parte dalla
// cartella del plugin ma dal punto da cui Electron sta valutando — ed e'
// quella la riga `electron/js2c/renderer_init` dell'errore. Un plugin con
// piu' sorgenti ha bisogno di un impacchettatore che le unisca prima
// dell'installazione; questo di proposito non ce l'ha (si installa copiando
// la cartella), quindi **la sorgente e' una sola**. Lo tiene fermo
// la prova «caricamento_come_obsidian», che carica il
// plugin imitando Obsidian invece di Node.
//
// Uso: t('obsidian.common.cancel')                          // semplice
//      t('obsidian.error.fetch_failed', { status: 401 })    // {nome} sostituito
//      t('obsidian.import_summary.total', { count: n })     // plurale (sotto)
//
// Le chiavi sono piatte, in inglese, separate da punti, con davanti
// "obsidian." (lo spazio di nomi di questo plugin). `IT` e' la lingua di
// partenza e di riferimento; `EN` porta le stesse chiavi.
//
// Una voce al plurale tiene DUE forme in una stringa sola, separate da
// " | " (spazio barra spazio): "{count} nota | {count} note". t() prende la
// prima quando values.count === 1, la seconda altrimenti (lo zero sta col
// plurale, come si parla). Una voce non plurale non ha " | " e si usa
// com'e'.

// ── Lingua attiva ──
//
// PUNTO UNICO in cui si decide quale catalogo usare. Oggi fissato a "it" di
// proposito (valore di partenza, come richiesto) — la propagazione dal
// server (impostazione dell'account Kolibre, leggibile ad es. subito dopo il
// login nella scheda Impostazioni, o salvata insieme a settings.authToken in
// data.json) si collega QUI, sostituendo l'assegnazione sottostante con la
// lettura di quel valore. Nessun altro punto di questo modulo, né alcun
// chiamante in main.js, deve sapere come quel valore arriva: tutti passano
// per kolibre_lingua.t().
// L'inglese e' il predefinito e il ripiego (dal 07/10/2026): era l'italiano,
// e il catalogo inglese non lo leggeva nessuno. Resta una costante — far
// seguire la lingua di Obsidian e' un lavoro a parte, segnato nel roadmap.
const ACTIVE_LANG = 'en';

const IT = {
    // ── Etichette scritte nelle note generate (non solo "chrome" del plugin:
    // questo è il testo che l'utente legge davvero, ogni volta che apre una
    // nota importata) ──
    'obsidian.template.default_header': 'Titolo: {{title}}\nAutore: {{author}}',
    'obsidian.source.device': 'Dispositivo',
    'obsidian.source.calibre': 'Calibre',
    'obsidian.source.web': 'Web',
    'obsidian.notice.only_markers_renewed': 'Niente di nuovo. Rinnovato {count} marcatore al formato nuovo. | Niente di nuovo. Rinnovati {count} marcatori al formato nuovo.',
    'obsidian.block.highlight_label': 'Evidenziazione',
    'obsidian.block.note_label': 'Nota:',
    'obsidian.block.no_chapter_heading': 'Senza capitolo',
    'obsidian.block.no_toc_place_heading': 'Note senza un posto nell\u0027indice',

    // ── Comandi (Command Palette) ──
    'obsidian.command.import': 'Importa evidenziazioni da Kolibre',
    'obsidian.command.reimport_all': 'Reimporta TUTTE le evidenziazioni (rifà i file, tiene quello che hai scritto)',
    'obsidian.command.check_update': 'Controlla aggiornamenti del plugin',

    // ── Modale di riepilogo importazione ──
    'obsidian.import_summary.title': 'Kolibre — Importazione completata',
    'obsidian.import_summary.total': '{count} evidenziazione importata in totale. | {count} evidenziazioni importate in totale.',
    'obsidian.import_summary.carried': 'Aggiornato {count} brano cambiato in Kolibre. | Aggiornati {count} brani cambiati in Kolibre.',
    'obsidian.import_summary.left': '{count} file non ricreato: l\u0027hai cancellato tu e non c\u0027era niente di nuovo da scriverci. | {count} file non ricreati: li hai cancellati tu e non c\u0027era niente di nuovo da scriverci.',
    'obsidian.import_summary.rebuilt_files_heading': 'Rifatti ({count})',
    'obsidian.import_summary.rebuilt_detail': 'rigenerati da Kolibre: {rigenerati} · lasciati com\u0027erano: {lasciati} · nuovi: {nuovi} · spostati in «Scritto a mano, da ricollocare»: {ricollocati}',
    'obsidian.import_summary.header_left': 'intestazione modificata a mano, lasciata',
    'obsidian.import_summary.resolved': 'Risolto {count} conflitto come avevi scelto in Kolibre. | Risolti {count} conflitti come avevi scelto in Kolibre.',
    'obsidian.import_summary.renewed': 'Rinnovato {count} marcatore al formato nuovo. | Rinnovati {count} marcatori al formato nuovo.',
    'obsidian.import_summary.blocked': '{count} libro lasciato stare, perche\u0027 bloccato da Kolibre. | {count} libri lasciati stare, perche\u0027 bloccati da Kolibre.',
    'obsidian.import_summary.new_files_heading': 'Nuovi file ({count})',
    'obsidian.import_summary.updated_files_heading': 'File aggiornati ({count})',
    'obsidian.import_summary.file_line': '{title} — {count} nota | {title} — {count} note',
    'obsidian.import_summary.file_line_added': '{title} — +{count} nota | {title} — +{count} note',
    'obsidian.import_summary.no_changes': 'Nessuna modifica ai file.',

    // ── Modale di conferma (reimportazione completa) ──
    'obsidian.reimport.title': 'Kolibre — Reimporta tutte le evidenziazioni',
    'obsidian.reimport.message': 'Ogni file di evidenziazioni nella cartella di destinazione verrà rifatto: si rigenera solo '
        + 'quello che è identico a ciò che Kolibre aveva scritto. Tutto ciò che hai scritto o modificato resta com\u0027è; '
        + 'se non ha più un posto, finisce in fondo al file, in «Scritto a mano, da ricollocare». Procedere?',
    'obsidian.reimport.confirm_button': 'Rifai tutto',

    'obsidian.ricollocare.title': 'Scritto a mano, da ricollocare',
    'obsidian.ricollocare.origin_heading': '*↳ Veniva da: il titolo «{titolo}», che non corrisponde più a nessun capitolo ({dove}).*',
    'obsidian.ricollocare.origin_duplicate_heading': '*↳ Veniva da: un secondo titolo «{titolo}» ({dove}).*',
    'obsidian.ricollocare.origin_block': '*↳ Veniva da: blocco della nota {id}, non più sul server ({dove}).*',
    'obsidian.ricollocare.origin_duplicate_block': '*↳ Veniva da: un secondo blocco della nota {id} ({dove}).*',
    'obsidian.ricollocare.under': 'sotto «{titolo}»',
    'obsidian.ricollocare.top': 'in testa al file',

    // ── Scheda Impostazioni ──
    'obsidian.settings.section_login': 'Collegamento',
    'obsidian.settings.connection_name': 'Collegamento a Kolibre',
    'obsidian.settings.connected_as': '✓ Collegato come {username}.',
    'obsidian.settings.not_connected': 'Non collegato: scrivi qui sotto un codice d\'accoppiamento, oppure un token.',
    'obsidian.settings.token_name': 'Token',
    'obsidian.settings.token_desc': 'Un token d\'applicazione (kolibre_app_…) creato a mano nella pagina dei token del sito.',
    'obsidian.settings.token_button': 'Usa',
    'obsidian.settings.token_success': '✓ Collegato come {username}.',
    'obsidian.error.token_not_app': 'Il token deve essere un token d\'applicazione: comincia con kolibre_app_.',
    'obsidian.error.token_not_valid': 'Il server non riconosce questo token: è sbagliato o è stato revocato.',
    'obsidian.token.name_vault': 'Obsidian ({vault})',
    'obsidian.settings.server_url_name': 'URL del server',
    'obsidian.settings.server_url_desc': 'Indirizzo del tuo server Kolibre, es. http://192.168.1.100:8081',
    'obsidian.token.name': 'Obsidian',
    'obsidian.notice.password_tolta': 'Kolibre: la password salvata nel vault è stata cancellata, e il plugin non la usa più. Collegalo dalle impostazioni con un codice d\'accoppiamento creato nel sito.',
    'obsidian.settings.pairing_name': 'Codice d\'accoppiamento',
    'obsidian.settings.pairing_desc': 'Nel sito di Kolibre: Dispositivi ▸ Collega un client ▸ Crea un codice. Vale un quarto d\'ora e una volta sola: il plugin lo scambia con un token suo, e nessuna password passa di qui.',
    'obsidian.settings.pairing_button': 'Accoppia',
    'obsidian.settings.pairing_success': '✓ Accoppiato: entrato come {username}.',
    'obsidian.error.pairing_empty': 'Scrivi il codice creato nel sito.',
    'obsidian.error.pairing_not_found': 'Codice sconosciuto, scaduto o già usato: creane un altro dal sito.',
    'obsidian.error.pairing_invalid': 'Il codice è di dieci caratteri, lettere e numeri (trattini e spazi non contano).',
    'obsidian.error.pairing_rate_limited': 'Troppi codici sbagliati da questo computer: riprova fra qualche minuto.',
    'obsidian.error.pairing_failed': 'Accoppiamento non riuscito (HTTP {status}). {message}',
    'obsidian.settings.section_output': 'Output',
    'obsidian.settings.output_folder_name': 'Cartella di destinazione',
    'obsidian.settings.output_folder_desc': 'Percorso relativo alla root del vault. Digita per filtrare le cartelle esistenti.',
    'obsidian.settings.filename_template_name': 'Template nome file',
    'obsidian.settings.filename_template_desc': 'Usa {{title}} e {{author}}. Es: {{title}} → "Titolo del libro.md"',
    'obsidian.settings.section_header_template': 'Intestazione nota libro',
    'obsidian.settings.header_template_desc': 'Testo inserito in cima ad ogni <em>nuovo</em> file creato. Le note esistenti non vengono modificate.<br>'
        + 'Variabili disponibili: <code>{{title}}</code>, <code>{{author}}</code>, <code>{{date}}</code>, '
        + '<code>{{year}}</code>, <code>{{filename}}</code>. Lascia vuoto per nessuna intestazione.',
    'obsidian.settings.header_template_name': 'Template intestazione',
    'obsidian.settings.section_updates': 'Aggiornamenti',
    'obsidian.settings.plugin_version_name': 'Versione del plugin',
    'obsidian.settings.plugin_version_desc': 'Installata: v{version}. Il plugin si aggiorna dal tuo server Kolibre, '
        + 'senza reinstallarlo a mano.',
    'obsidian.settings.check_update_button': 'Controlla aggiornamenti',
    'obsidian.settings.checking_updates': 'Controllo…',
    'obsidian.settings.already_latest': 'Installata: v{version}. È già l\'ultima disponibile.',
    'obsidian.settings.update_found_installing': 'Trovata la v{version}, la installo…',

    // ── Comune ──
    'obsidian.common.cancel': 'Annulla',
    'obsidian.common.close': 'Chiudi',

    // ── Errori (sollevati come Error, mostrati via Notice o nella scheda Impostazioni) ──
    'obsidian.error.unreachable': 'Impossibile raggiungere {url} — {message}',
    'obsidian.error.session_expired': 'Il collegamento con Kolibre non vale più: collegati di nuovo dalle impostazioni con un codice d\'accoppiamento (nel sito: Dispositivi ▸ Collega un client ▸ Crea un codice).',
    'obsidian.error.fetch_failed': 'Errore nel recupero delle evidenziazioni (HTTP {status}).',
    'obsidian.error.not_configured': 'Configura prima l\'indirizzo del server.',
    'obsidian.error.server_responded': 'Il server ha risposto {status}.',
    'obsidian.error.invalid_file_list': 'Il server non ha restituito un elenco di file valido.',
    'obsidian.error.file_fetch_failed': '{file}: il server ha risposto {status}.',
    'obsidian.error.incomplete_download': '{file}: scaricato incompleto ({actual} byte invece di {expected}).',
    'obsidian.error.checksum_mismatch': '{file}: il contenuto non corrisponde a quello dichiarato dal server.',

    // ── Notice (avvisi a schermo) ──
    'obsidian.notice.update_already_current': 'Kolibre: il plugin è già aggiornato (v{version}).',
    'obsidian.notice.update_installed_reloading': 'Kolibre: aggiornato alla v{version}, ricarico il plugin…',
    'obsidian.notice.reload_failed': 'Kolibre: v{version} installata, ma il ricaricamento automatico non è riuscito. '
        + 'Riavvia Obsidian per usarla.',
    'obsidian.notice.update_failed': 'Kolibre: aggiornamento non riuscito — {message}',
    'obsidian.notice.not_configured': 'Kolibre: configura il server e accedi dalle impostazioni.',
    'obsidian.notice.importing': 'Kolibre: importazione in corso…',
    'obsidian.notice.full_reimporting': 'Kolibre: reimportazione completa in corso…',
    'obsidian.notice.ricreati': 'Kolibre: {count} file ricreati da zero, come chiesto dal server. Le versioni vecchie sono nel cestino del vault (.trash).',
    'obsidian.notice.no_highlights_found': 'Kolibre: nessuna evidenziazione trovata.',
    'obsidian.notice.nothing_new': 'Kolibre: nessuna nuova evidenziazione da aggiungere.',
    'obsidian.notice.generic_error': 'Kolibre errore: {message}',

    // ── Quello che finisce DENTRO le note del vault ──
    //
    // Non erano nel catalogo: erano scritte nel codice, in italiano, e con il
    // plugin in inglese una nota importata portava comunque «Senza titolo» e
    // una data all'italiana. Il conteggio delle chiavi non le vedeva, perche'
    // guarda i cataloghi e non il codice (trovate il 07/11/2026, corrette
    // l'08/11).
    'obsidian.note.untitled': 'Senza titolo',
    'obsidian.note.unknown_author': 'Sconosciuto',
    'obsidian.note.default_filename': 'nota',
    // Il formato della data e' una SCELTA di lingua, quindi sta qui: e' il
    // nome del locale che `toLocaleDateString` deve usare.
    'obsidian.note.date_locale': 'it-IT',
};

const EN = {
    'obsidian.template.default_header': 'Title: {{title}}\nAuthor: {{author}}',
    'obsidian.source.device': 'Device',
    'obsidian.source.calibre': 'Calibre',
    'obsidian.source.web': 'Web',
    'obsidian.notice.only_markers_renewed': 'Nothing new. Renewed {count} marker to the new format. | Nothing new. Renewed {count} markers to the new format.',
    'obsidian.block.highlight_label': 'Highlight',
    'obsidian.block.note_label': 'Note:',
    'obsidian.block.no_chapter_heading': 'No chapter',
    'obsidian.block.no_toc_place_heading': 'Notes without a place in the table of contents',

    'obsidian.command.import': 'Import highlights from Kolibre',
    'obsidian.command.reimport_all': 'Reimport ALL highlights (rebuilds the files, keeps what you wrote)',
    'obsidian.command.check_update': 'Check for plugin updates',

    'obsidian.import_summary.title': 'Kolibre — Import complete',
    'obsidian.import_summary.total': '{count} highlight imported in total. | {count} highlights imported in total.',
    'obsidian.import_summary.carried': 'Updated {count} passage that changed in Kolibre. | Updated {count} passages that changed in Kolibre.',
    'obsidian.import_summary.left': '{count} file not recreated: you deleted it and there was nothing new to write in it. | {count} files not recreated: you deleted them and there was nothing new to write in them.',
    'obsidian.import_summary.rebuilt_files_heading': 'Rebuilt ({count})',
    'obsidian.import_summary.rebuilt_detail': 'regenerated by Kolibre: {rigenerati} · left as they were: {lasciati} · new: {nuovi} · moved to “Written by hand, to be placed again”: {ricollocati}',
    'obsidian.import_summary.header_left': 'header edited by hand, left as it was',
    'obsidian.import_summary.resolved': 'Resolved {count} conflict the way you chose in Kolibre. | Resolved {count} conflicts the way you chose in Kolibre.',
    'obsidian.import_summary.renewed': 'Renewed {count} marker to the new format. | Renewed {count} markers to the new format.',
    'obsidian.import_summary.blocked': 'Left {count} book alone, blocked from Kolibre. | Left {count} books alone, blocked from Kolibre.',
    'obsidian.import_summary.new_files_heading': 'New files ({count})',
    'obsidian.import_summary.updated_files_heading': 'Updated files ({count})',
    'obsidian.import_summary.file_line': '{title} — {count} note | {title} — {count} notes',
    'obsidian.import_summary.file_line_added': '{title} — +{count} note | {title} — +{count} notes',
    'obsidian.import_summary.no_changes': 'No changes to any file.',

    'obsidian.reimport.title': 'Kolibre — Reimport all highlights',
    'obsidian.reimport.message': 'Every highlight file in the destination folder will be rebuilt: only what is identical '
        + 'to what Kolibre wrote gets regenerated. Everything you wrote or edited stays as it is; if it no longer has a '
        + 'place, it goes to the end of the file, under “Written by hand, to be placed again”. Proceed?',
    'obsidian.reimport.confirm_button': 'Rebuild everything',

    'obsidian.ricollocare.title': 'Written by hand, to be placed again',
    'obsidian.ricollocare.origin_heading': '*↳ Came from: the heading “{titolo}”, which no longer matches any chapter ({dove}).*',
    'obsidian.ricollocare.origin_duplicate_heading': '*↳ Came from: a second heading “{titolo}” ({dove}).*',
    'obsidian.ricollocare.origin_block': '*↳ Came from: the block of note {id}, no longer on the server ({dove}).*',
    'obsidian.ricollocare.origin_duplicate_block': '*↳ Came from: a second block of note {id} ({dove}).*',
    'obsidian.ricollocare.under': 'under “{titolo}”',
    'obsidian.ricollocare.top': 'at the top of the file',

    'obsidian.settings.section_login': 'Connection',
    'obsidian.settings.connection_name': 'Connection to Kolibre',
    'obsidian.settings.connected_as': '✓ Connected as {username}.',
    'obsidian.settings.not_connected': 'Not connected: enter a pairing code below, or a token.',
    'obsidian.settings.token_name': 'Token',
    'obsidian.settings.token_desc': 'An application token (kolibre_app_…) made by hand on the tokens page of the web app.',
    'obsidian.settings.token_button': 'Use',
    'obsidian.settings.token_success': '✓ Connected as {username}.',
    'obsidian.error.token_not_app': 'The token must be an application token: it starts with kolibre_app_.',
    'obsidian.error.token_not_valid': 'The server does not recognise this token: it is wrong or was revoked.',
    'obsidian.token.name_vault': 'Obsidian ({vault})',
    'obsidian.settings.server_url_name': 'Server URL',
    'obsidian.settings.server_url_desc': 'Address of your Kolibre server, e.g. http://192.168.1.100:8081',
    'obsidian.token.name': 'Obsidian',
    'obsidian.notice.password_tolta': 'Kolibre: the password saved in the vault has been deleted, and the plugin no longer uses it. Connect it from the settings with a pairing code made in the web app.',
    'obsidian.settings.pairing_name': 'Pairing code',
    'obsidian.settings.pairing_desc': 'In the Kolibre web app: Devices ▸ Pair a client ▸ Create a code. It works for fifteen minutes and once only: the plugin exchanges it for a token of its own, and no password goes through here.',
    'obsidian.settings.pairing_button': 'Pair',
    'obsidian.settings.pairing_success': '✓ Paired: signed in as {username}.',
    'obsidian.error.pairing_empty': 'Type the code you created in the web app.',
    'obsidian.error.pairing_not_found': 'Unknown, expired or already used code: create a new one in the web app.',
    'obsidian.error.pairing_invalid': 'The code is ten characters, letters and digits (dashes and spaces do not count).',
    'obsidian.error.pairing_rate_limited': 'Too many wrong codes from this computer: try again in a few minutes.',
    'obsidian.error.pairing_failed': 'Pairing failed (HTTP {status}). {message}',
    'obsidian.settings.section_output': 'Output',
    'obsidian.settings.output_folder_name': 'Destination folder',
    'obsidian.settings.output_folder_desc': 'Path relative to the vault root. Type to filter existing folders.',
    'obsidian.settings.filename_template_name': 'Filename template',
    'obsidian.settings.filename_template_desc': 'Use {{title}} and {{author}}. E.g.: {{title}} → "Book title.md"',
    'obsidian.settings.section_header_template': 'Book note header',
    'obsidian.settings.header_template_desc': 'Text inserted at the top of every <em>new</em> file created. Existing notes are never changed.<br>'
        + 'Available variables: <code>{{title}}</code>, <code>{{author}}</code>, <code>{{date}}</code>, '
        + '<code>{{year}}</code>, <code>{{filename}}</code>. Leave blank for no header.',
    'obsidian.settings.header_template_name': 'Header template',
    'obsidian.settings.section_updates': 'Updates',
    'obsidian.settings.plugin_version_name': 'Plugin version',
    'obsidian.settings.plugin_version_desc': 'Installed: v{version}. The plugin updates itself from your Kolibre server, '
        + 'with no manual reinstall.',
    'obsidian.settings.check_update_button': 'Check for updates',
    'obsidian.settings.checking_updates': 'Checking…',
    'obsidian.settings.already_latest': 'Installed: v{version}. Already the latest available.',
    'obsidian.settings.update_found_installing': 'Found v{version}, installing…',

    'obsidian.common.cancel': 'Cancel',
    'obsidian.common.close': 'Close',

    'obsidian.error.unreachable': 'Could not reach {url} — {message}',
    'obsidian.error.session_expired': 'The connection to Kolibre is no longer valid: connect again from the settings with a pairing code (in the web app: Devices ▸ Pair a client ▸ Create a code).',
    'obsidian.error.fetch_failed': 'Error retrieving highlights (HTTP {status}).',
    'obsidian.error.not_configured': 'First set up the server address.',
    'obsidian.error.server_responded': 'The server responded {status}.',
    'obsidian.error.invalid_file_list': 'The server did not return a valid file list.',
    'obsidian.error.file_fetch_failed': '{file}: the server responded {status}.',
    'obsidian.error.incomplete_download': '{file}: incomplete download ({actual} bytes instead of {expected}).',
    'obsidian.error.checksum_mismatch': '{file}: content does not match what the server declared.',

    'obsidian.notice.update_already_current': 'Kolibre: the plugin is already up to date (v{version}).',
    'obsidian.notice.update_installed_reloading': 'Kolibre: updated to v{version}, reloading the plugin…',
    'obsidian.notice.reload_failed': 'Kolibre: v{version} installed, but automatic reload failed. '
        + 'Restart Obsidian to use it.',
    'obsidian.notice.update_failed': 'Kolibre: update failed — {message}',
    'obsidian.notice.not_configured': 'Kolibre: set up the server and sign in from the settings.',
    'obsidian.notice.importing': 'Kolibre: import in progress…',
    'obsidian.notice.full_reimporting': 'Kolibre: full reimport in progress…',
    'obsidian.notice.ricreati': 'Kolibre: {count} files recreated from scratch, as the server asked. The old versions are in the vault trash (.trash).',
    'obsidian.notice.no_highlights_found': 'Kolibre: no highlights found.',
    'obsidian.notice.nothing_new': 'Kolibre: no new highlights to add.',
    'obsidian.notice.generic_error': 'Kolibre error: {message}',

    // ── What ends up INSIDE the vault's notes ──
    // See the Italian catalog for why these are here and not in the code.
    'obsidian.note.untitled': 'Untitled',
    'obsidian.note.unknown_author': 'Unknown',
    'obsidian.note.default_filename': 'note',
    // Day-first, like the Italian one: these dates sit next to a page number
    // in a line of prose, and an unambiguous order reads better there than
    // the American convention.
    'obsidian.note.date_locale': 'en-GB',
};

const CATALOGS = { it: IT, en: EN };

/**
 * t(key, values): looks `key` up in the active language's catalog (falling
 * back to IT, then to the bare key itself, so a missing/mistyped key shows
 * up as visibly odd text on screen rather than throwing). When the stored
 * value has two forms separated by " | ", picks the first when
 * values.count === 1, the second otherwise — then interpolates {name}
 * placeholders from `values` (if given; a key with no `values` at all, like
 * obsidian.template.default_header, is returned completely untouched — this
 * is what keeps its own {{title}}/{{author}} template syntax intact, since
 * those are a DIFFERENT, user-facing template language this plugin's own
 * applyHeaderTemplate() substitutes later, not this module's {name}
 * interpolation).
 */
function t(key, values) {
    const catalog = CATALOGS[ACTIVE_LANG] || EN;
    let template = catalog[key] !== undefined ? catalog[key] : (EN[key] !== undefined ? EN[key] : key);

    const bar = template.indexOf(' | ');
    if (bar !== -1) {
        const singular = template.slice(0, bar);
        const plural = template.slice(bar + 3);
        const count = values ? values.count : undefined;
        template = (count === 1) ? singular : plural;
    }

    if (!values) return template;
    return template.replace(/\{([a-zA-Z_][a-zA-Z0-9_]*)\}/g, (match, name) => {
        const v = values[name];
        return (v === undefined || v === null) ? match : String(v);
    });
}

// ── Constants ─────────────────────────────────────────────────────────────

// Il numero di pagina scritto dentro un blocco: serve per rimettere una
// nota nuova al suo posto fra quelle che ci sono gia'.
const PAGE_IN_BLOCK_RE = /📄\s*p\.(\d+)/;

const DEFAULT_BOOK_HEADER = t('obsidian.template.default_header');

const DEFAULT_SETTINGS = {
    serverUrl: 'http://localhost:8081',
    username: '',
    // **La password NON si salva piu'** (05/11/2026). Fino a ieri stava qui,
    // nel `data.json` del plugin — cioè dentro il vault, la cartella che la
    // gente sincronizza fra computer e a volte mette in un repository git.
    // Non era una svista: serviva a rinnovare da sé l'accesso quando il
    // token di sessione scadeva dopo sette giorni («ogni tanto mi salta la
    // connessione e devo riaccedere», difetto riscontrato in uso).
    //
    // Adesso l'accesso si fa una volta e in cambio si riceve un **token per
    // l'applicazione** (`kolibre_app_…`), che non scade e si può revocare dal
    // portale. La password serve solo nel momento in cui lo si chiede, e non
    // viene scritta da nessuna parte.
    authToken: '',
    outputFolder: 'Libri',
    filenameTemplate: '{{title}}',
    bookHeaderTemplate: DEFAULT_BOOK_HEADER,
};

// ── Utility ───────────────────────────────────────────────────────────────

function sanitizeFilename(name) {
    return name.replace(/[/\\:*?"<>|#[\]^]/g, '_').trim().slice(0, 200);
}

function applyFilenameTemplate(template, book) {
    return sanitizeFilename(
        template
            .replace(/\{\{\s*title\s*\}\}/gi, book.title || t('obsidian.note.untitled'))
            .replace(/\{\{\s*authors?\s*\}\}/gi, book.author || t('obsidian.note.unknown_author'))
            .trim()
    );
}

/**
 * Apply the book header template, replacing all supported variables.
 * Supported: {{title}}, {{author}}, {{date}}, {{year}}, {{filename}}.
 */
function applyHeaderTemplate(template, bookData, filenameBase) {
    const today = new Date().toLocaleDateString(t('obsidian.note.date_locale'), {
        day: '2-digit', month: '2-digit', year: 'numeric',
    });
    const year = String(new Date().getFullYear());
    return template
        .replace(/\{\{\s*title\s*\}\}/gi, bookData.title || t('obsidian.note.untitled'))
        .replace(/\{\{\s*authors?\s*\}\}/gi, bookData.author || t('obsidian.note.unknown_author'))
        .replace(/\{\{\s*date\s*\}\}/gi, today)
        .replace(/\{\{\s*year\s*\}\}/gi, year)
        .replace(/\{\{\s*filename\s*\}\}/gi, filenameBase || sanitizeFilename(bookData.title || t('obsidian.note.default_filename')));
}

// ── I titoli: l'indice dell'EPUB ──────────────────────────────────────────
//
// **Il modello (P)** (Q22, 03/12/2026). Il file di un libro e' un
// sottoinsieme fedele del libro: i titoli sono le voci dell'indice dell'EPUB
// ai loro livelli (`#` per una voce di primo livello, `##` per il secondo,
// ...), solo quelle che portano a una nota (la voce della nota e i suoi
// antenati), nell'ordine dell'indice, e sotto ciascuna le note che ci
// stanno. Il server manda l'indice COMPLETO una volta per libro
// (`libri[id].indice`: titolo, livello e ordine di ogni voce) e, per ogni
// nota, la sua `voce`: l'ordine nell'indice. Il ramo (gli antenati) si
// ricava dall'indice; i titoli si scrivono solo per le voci che portano a
// una nota. L'indice intero serve anche al rifacimento, per riconoscere un
// titolo che era una voce e che non ha piu' note.
//
// Una nota senza voce (un PDF, una nota senza punto nel libro, un punto non
// ritrovato) porta solo l'etichetta del lettore (`chapter`, un pezzo): va
// **in fondo**, sotto il titolo di raccolta «Note senza un posto
// nell'indice», con la sua etichetta (o «Senza capitolo») un livello sotto,
// prima di «Scritto a mano, da ricollocare» se c'e'. Cosi' un'etichetta
// uguale al titolo di una voce non si confonde col capitolo vero.
//
// Fino al 03/12/2026 i titoli venivano da una stringa «Parte ▸ Capitolo»
// spezzata sul separatore: il separatore non c'e' piu', ne' qui ne' sul
// server.

/** I `#` di un titolo di quel livello: Markdown ne conosce sei. */
function cancelletti(livello) {
    return '#'.repeat(Math.min(Math.max(livello, 1), 6));
}

/** L'etichetta del lettore di una nota senza voce, o «Senza capitolo». */
function etichettaDellaNota(hl) {
    const e = (hl.chapter == null ? '' : String(hl.chapter)).trim();
    return e || t('obsidian.block.no_chapter_heading');
}

/** I titoli possibili della raccolta delle note senza voce, in tutte e due le lingue. */
function titoliDellaRaccolta() {
    return new Set([IT['obsidian.block.no_toc_place_heading'], EN['obsidian.block.no_toc_place_heading']]);
}

/**
 * Il ramo di ogni voce dell'indice completo: {ordine -> [voci dalla radice,
 * lei in fondo]}. L'indice e' in ordine, coi livelli: gli antenati di una
 * voce sono l'ultima voce vista a ogni livello sopra il suo.
 */
function ramiDellIndice(indice) {
    const rami = new Map();
    let pila = [];
    for (const v of indice || []) {
        const livello = Math.max(1, Number(v.livello) || 1);
        pila = pila.slice(0, livello - 1);
        pila[livello - 1] = { titolo: String(v.titolo), livello, ordine: Number(v.ordine) };
        rami.set(Number(v.ordine), pila.filter(x => x !== undefined));
    }
    return rami;
}

/**
 * Le sezioni del file di un libro, in ordine: prima le voci dell'indice che
 * servono (la voce di ogni nota e i suoi antenati, nell'ordine dell'indice,
 * al loro livello), poi la raccolta delle note senza voce, con le loro
 * etichette un livello sotto, in ordine di pagina. Ogni sezione:
 * `{ chiave, titolo, livello, catena, note }`, con le note in ordine di
 * pagina (a pari pagina, l'ordine di arrivo). Una nota la cui voce non e'
 * nell'indice vale come senza voce.
 */
function sezioniDelLibro(highlights, indice) {
    const rami = ramiDellIndice(indice);
    const voci = new Map();
    const etichette = new Map();
    for (const hl of highlights) {
        const ramo = hl.voce == null ? null : rami.get(Number(hl.voce));
        if (ramo && ramo.length) {
            const catena = [];
            for (const v of ramo) {
                catena.push(v.titolo);
                const chiave = `v${v.ordine}`;
                if (!voci.has(chiave)) {
                    voci.set(chiave, { chiave, titolo: v.titolo, livello: catena.length,
                                       ordine: v.ordine, catena: catena.slice(), note: [] });
                }
            }
            voci.get(`v${Number(hl.voce)}`).note.push(hl);
        } else {
            const titolo = etichettaDellaNota(hl);
            const chiave = `e${titolo}`;
            if (!etichette.has(chiave)) {
                etichette.set(chiave, { chiave, titolo, livello: 2,
                                        catena: [t('obsidian.block.no_toc_place_heading'), titolo], note: [] });
            }
            etichette.get(chiave).note.push(hl);
        }
    }
    const perPagina = (a, b) => (a.page || Infinity) - (b.page || Infinity);
    for (const sez of [...voci.values(), ...etichette.values()]) sez.note.sort(perPagina);
    const primaPagina = (sez) => (sez.note.length ? (sez.note[0].page || Infinity) : Infinity);
    const raccolta = etichette.size ? [{
        chiave: 'raccolta', titolo: t('obsidian.block.no_toc_place_heading'), livello: 1,
        catena: [t('obsidian.block.no_toc_place_heading')], note: [], raccolta: true,
    }] : [];
    return [
        ...[...voci.values()].sort((a, b) => a.ordine - b.ordine),
        ...raccolta,
        ...[...etichette.values()].sort((a, b) => primaPagina(a) - primaPagina(b)
            || (a.titolo < b.titolo ? -1 : a.titolo > b.titolo ? 1 : 0)),
    ];
}

// ── Identita', impronta, confine ──────────────────────────────────────────
//
// **Il marcatore e' un confine, e porta due cose.** In fondo alla parte di
// un blocco scritta da Kolibre sta una riga come
//
//     <!-- kolibre-hl id:n7k2p4m9qt base:6b2138ef69352299 -->
//
// e vuol dire: sopra di me scrive Kolibre, **sotto scrivi tu e io non
// leggo nemmeno**. Il caso piu' frequente — «ho aggiunto un link mio, un
// pensiero, un'ancora» — smette di essere un conflitto, perche' sta sotto
// il confine.
//
// `id:` e' il **nome durevole** della nota (dieci caratteri, vedi
// `backend/app/services/identita_durevole.py`). Prima qui stava il numero
// di riga del database, che si muove: una nota orfana promossa cambia
// numero, due note che si riaccoppiano ne perdono uno, e **un numero
// liberato da una cancellazione viene riusato da SQLite** — cioe' il
// marcatore avrebbe finito per indicare una nota completamente diversa.
// Misurato, non temuto.
//
// `base:` e' l'impronta del brano **come Kolibre l'ha scritto l'ultima
// volta**. E' la terza voce del confronto a tre vie: dalla base, da com'e'
// il brano adesso nel file e da com'e' adesso sul server escono quattro
// casi, e tre si risolvono da se'. Solo «cambiato da tutte due le parti»
// e' un conflitto vero, e lo decidi tu dalla pagina di Kolibre.
//
// L'altra meta' di questo confronto e' in Python
// (`services/appunti_nel_vault.impronta_del_brano`): **le due devono
// normalizzare allo stesso modo**, altrimenti ogni blocco sembrerebbe
// modificato. Gli spazi di qualunque tipo diventano uno spazio solo, si
// tolgono quelli ai bordi, e **non si tocca nient'altro** — una correzione
// di refuso dentro una citazione deve risultare una modifica, perche' lo
// e'. La prova «struttura_delle_note» fissa le stesse coppie (testo,
// impronta) che fissa la prova Python: e' il modo di controllare che le due
// parti si capiscano.
// Il nome accetta lettere, cifre, `_` e `-` e non solo cifre: oltre ai nomi
// durevoli ci passano gli id di ripiego dei libri non accoppiati, che
// arrivano dal server come "orphan-12" (vedi export_annotations). Con `\d+`
// qui il plugin li SCRIVEVA e poi non li RILEGGEVA, e ogni sincronizzazione
// riaggiungeva le stesse note in coda, all'infinito: difetto vero, costato
// un vault pieno di duplicati.
const MARCATORE = /<!--\s*kolibre-hl\s+id:([A-Za-z0-9_-]+)(?:\s+base:([0-9a-f]{16}))?\s*-->/;

// Il marcatore delle versioni fino alla 1.3.1: solo il numero, e attaccato
// ai due punti (`kolibre-hl:7`), cosi' i due non si confondono mai. Si
// legge ancora, e si **riscrive** nel formato nuovo appena si sa a quale
// nome durevole corrisponde quel numero — vedi rinnovaIMarcatori. Senza
// quella riscrittura ogni nota gia' importata sarebbe stata riaggiunta in
// coda al file, cioe' un duplicato per ogni nota del vault.
const MARCATORE_VECCHIO = /<!--\s*kolibre-hl:([A-Za-z0-9_-]+)\s*-->/;

// La riga di metadati di un blocco: comincia con `*` e contiene la data.
// Serve per sapere dove comincia la parte di Kolibre dentro un pezzo di
// file che puo' contenere anche le intestazioni dei capitoli sopra — e il
// titolo di un capitolo le virgolette ce le puo' avere.
const RIGA_META = /^\*.*🗓.*$/gm;

// Dove comincia la nota scritta nel lettore, dentro la parte di Kolibre.
const INIZIO_NOTA = /\n\*✍🏻\s/;

/** Sedici caratteri esadecimali. Vedi il commento qui sopra per il perche'. */
function impronta(testo) {
    const pulito = String(testo == null ? '' : testo).replace(/\s+/g, ' ').trim();
    return nodeCrypto.createHash('sha256').update(pulito, 'utf8').digest('hex').slice(0, 16);
}

/** Il nome durevole di una nota, col numero come ripiego per un server piu' vecchio di questo plugin. */
function nomeDurevole(hl) {
    return hl.id_durevole ? String(hl.id_durevole) : String(hl.id);
}

function marcatoreDi(hl) {
    return `<!-- kolibre-hl id:${nomeDurevole(hl)} base:${impronta(hl.text)} -->`;
}

/**
 * Il marcatore di un pezzo di file, in uno dei due formati, o null.
 * `intero` e' il testo esatto trovato: serve per sostituirlo senza toccare
 * nient'altro.
 */
function leggiIlMarcatore(pezzo) {
    const nuovo = pezzo.match(MARCATORE);
    if (nuovo) return { nome: nuovo[1], base: nuovo[2] || null, vecchio: false, intero: nuovo[0] };
    const vecchio = pezzo.match(MARCATORE_VECCHIO);
    if (vecchio) return { nome: vecchio[1], base: null, vecchio: true, intero: vecchio[0] };
    return null;
}

/**
 * Il brano citato dentro un blocco, **come sta scritto nel file adesso** —
 * cioe' la cosa di cui si calcola l'impronta per sapere se tu l'hai
 * cambiato.
 *
 * Si naviga per confini certi, non a indovinare: si taglia al marcatore
 * (sotto c'e' roba tua), si parte dall'ultima riga di metadati (sopra ci
 * possono essere le intestazioni dei capitoli), si taglia alla riga della
 * nota del lettore (una nota puo' contenere virgolette).
 *
 * **Due formati, una lettura sola** (23/11/2026, plugin 1.6.0). Fino alla
 * 1.5.0 il brano era scritto fra virgolette («Assolutamente odioso e non
 * richiesto»); dalla 1.6.0 e' nudo. Le note vecchie restano in giro,
 * quindi si provano TUTTE E DUE le letture — quella nuova (tutta la zona)
 * e quella vecchia (fra la prima e l'ultima virgoletta) — e decide
 * l'impronta `base:` del marcatore: la lettura che combacia con la base
 * vince, perche' combaciare con l'impronta del server non e' un caso.
 * Se nessuna combacia (l'hai modificato tu) vale la lettura nuova, con una
 * prudenza: una zona che inizia E finisce con una virgoletta e' quasi
 * certamente un blocco vecchio ritoccato, e le virgolette di contorno sono
 * di Kolibre, non tue — si tolgono. Il caso limite dichiarato: una nota
 * modificata a mano il cui testo inizia e finisce con virgolette TUE viene
 * letta senza. Inevitabile e innocuo: al primo allineamento col server il
 * blocco si riscrive e la lettura torna univoca.
 *
 * `null` se il brano non si riesce a leggere (zona vuota). Chi chiama non
 * deve mai trattare quel null come «cambiato»: vedi improntaAttuale.
 */
function branoDelBlocco(pezzo, base) {
    const m = leggiIlMarcatore(pezzo);
    let zona = m ? pezzo.slice(0, pezzo.indexOf(m.intero)) : pezzo;

    const righeMeta = [...zona.matchAll(RIGA_META)];
    if (righeMeta.length) {
        const ultima = righeMeta[righeMeta.length - 1];
        zona = zona.slice(ultima.index + ultima[0].length);
    }

    const nota = zona.search(INIZIO_NOTA);
    if (nota !== -1) zona = zona.slice(0, nota);

    // Lettura nuova: tutta la zona, nessuna virgoletta pretesa.
    const nuova = zona.trim();
    if (!nuova) return null;

    // Lettura vecchia: fra la prima e l'ultima virgoletta, come scriveva
    // il plugin fino alla 1.5.0.
    const primo = zona.indexOf('"');
    const ultimo = zona.lastIndexOf('"');
    const vecchia = (primo !== -1 && ultimo > primo) ? zona.slice(primo + 1, ultimo) : null;

    if (base) {
        if (impronta(nuova) === base) return nuova;
        if (vecchia !== null && impronta(vecchia) === base) return vecchia;
    }
    // Nessuna lettura combacia con la base (o la base non c'e'): vale la
    // nuova, meno le eventuali virgolette di contorno (vedi sopra).
    if (nuova.length >= 2 && nuova.startsWith('"') && nuova.endsWith('"')) {
        return nuova.slice(1, -1);
    }
    return nuova;
}

/**
 * L'impronta del brano come sta nel file, da raccontare al server.
 *
 * **Quando il brano non si riesce a leggere si dichiara la base**, cioe'
 * «non l'ho cambiato io». Dire il vero (un'impronta di niente) farebbe
 * risultare il blocco cambiato da te, e se nel frattempo fosse cambiato
 * anche sul server diventerebbe un conflitto da decidere — per un difetto
 * di lettura mio. Nel dubbio non si disturba nessuno: e' la stessa scelta
 * prudente che fa il server per un blocco senza base.
 */
function improntaAttuale(pezzo, base) {
    const brano = branoDelBlocco(pezzo, base);
    return brano === null ? base : impronta(brano);
}

/**
 * Where a highlight came from, for the metadata line below — 'device' with
 * a still-registered device gets its real name; 'device' with no name
 * (device deleted since) and 'calibre'/'web' get a fixed generic label.
 * Matches backend/app/api/annotations.py::export_annotations's own
 * source/device_name fields.
 */
function formatHighlightSource(hl) {
    if (hl.source === 'device') return `📱 ${hl.device_name || t('obsidian.source.device')}`;
    if (hl.source === 'calibre') return `📚 ${t('obsidian.source.calibre')}`;
    return `🌐 ${t('obsidian.source.web')}`;
}

/**
 * One highlight block, WITHOUT the trailing "***" separator (callers join
 * blocks with that explicitly — keeps this function a pure formatter, and
 * keeps the separator convention in exactly one place: joinBlocks below).
 *
 * If there's no note, the whole "*✍🏻 Nota:*" line (label included) is
 * omitted — never an empty note label.
 */
function formatHighlightBlock(hl) {
    const dt = new Date(hl.created_at);
    const dateStr = isNaN(dt.getTime()) ? '' : dt.toLocaleString(t('obsidian.note.date_locale'), {
        day: '2-digit', month: '2-digit', year: 'numeric',
        hour: '2-digit', minute: '2-digit',
    });
    const pageSegment = hl.page ? `📄 p.${hl.page} · ` : '';
    const sourceSegment = ` · ${formatHighlightSource(hl)}`;
    // Il link alla nota dentro Kolibre, che il server manda insieme a ogni
    // riga (`link` in export_annotations, dal 05/11/2026). Serve a tornare
    // dall'appunto al punto preciso del libro: apre la nota nel lettore web
    // se il libro e' leggibile, la sua scheda altrimenti, e **risponde
    // qualcosa di sensato anche se quella nota non c'e' piu'**. Si omette
    // se il server e' piu' vecchio di questo plugin e non lo manda.
    const linkSegment = hl.link ? ` · [🔗 Kolibre](${hl.link})` : '';
    const text = (hl.text || '').replace(/\r\n/g, '\n').replace(/\n{3,}/g, '\n\n').trim();

    // Il brano e' nudo, senza virgolette attorno (23/11/2026, 1.6.0):
    // quelle di prima erano «assolutamente odiose e non richieste».
    let block = `*${t('obsidian.block.highlight_label')} ${pageSegment}🗓 ${dateStr}${sourceSegment}${linkSegment}*\n\n${text}\n`;
    if (hl.note && hl.note.trim()) {
        block += `\n*✍🏻 ${t('obsidian.block.note_label')}*\n${hl.note.trim()}\n`;
    }
    block += `\n${marcatoreDi(hl)}`;
    return block;
}

// Every block gets its OWN trailing separator — including the last one in a
// section (right before the next heading) and the very last one in the
// whole file. An earlier version only put "***" BETWEEN blocks, which
// silently dropped the separator exactly where a section had just one
// highlight, or at the end of the file — reported after real use.
function joinBlocks(blocks) {
    return blocks.map(b => `${b}\n\n***`).join('\n\n');
}

// ── Grouping ──────────────────────────────────────────────────────────────

/**
 * Raggruppa le evidenziazioni per libro, cioe' per `book_id` (1.7.1): un
 * file per libro. E' lo stesso giro per l'aggiornamento e per il reimport
 * completo. Fino alla 1.7.0 la chiave era biblioteca + titolo, e due libri
 * con lo stesso titolo nella stessa biblioteca finivano nello stesso file.
 */
function groupHighlightsByBook(highlights, libri) {
    const books = {};
    for (const hl of highlights) {
        const key = String(hl.book_id);
        if (!books[key]) {
            books[key] = {
                title: hl.book_title, author: hl.book_author,
                // Servono per far combaciare un file con le istruzioni del
                // server, che parlano di (biblioteca, id del libro). Dalla
                // 1.7.0 (Kolibre 2.0) l'id e' `book_id`, l'id di Kolibre:
                // `calibre_book_id` non arriva piu'.
                library: hl.library, book_id: hl.book_id,
                // L'indice completo dell'EPUB, una volta per libro (Q22).
                indice: ((libri || {})[String(hl.book_id)] || {}).indice || [],
                highlights: [],
            };
        }
        books[key].highlights.push(hl);
    }
    return books;
}

// ── New file ──────────────────────────────────────────────────────────────

/**
 * Il file nuovo di un libro: l'intestazione, poi le sezioni di
 * sezioniDelLibro (le voci dell'indice al loro livello e nel loro ordine,
 * poi le etichette delle note senza voce), ognuna con le sue note.
 */
function buildNewFile(bookData, settings, filenameBase) {
    const sections = sezioniDelLibro(bookData.highlights, bookData.indice);

    const headerTemplate = (settings && settings.bookHeaderTemplate != null)
        ? settings.bookHeaderTemplate
        : DEFAULT_BOOK_HEADER;

    let md = '';
    if (headerTemplate.trim()) {
        md = applyHeaderTemplate(headerTemplate, bookData, filenameBase);
        if (!md.endsWith('\n\n')) {
            if (!md.endsWith('\n')) md += '\n';
            md += '\n';
        }
    }

    for (const section of sections) {
        md += `${cancelletti(section.livello)} ${section.titolo}\n\n`;
        if (section.note.length) md += joinBlocks(section.note.map(formatHighlightBlock)) + '\n\n';
    }
    md = md.trimEnd() + '\n';
    // La chiave del libro nel frontmatter (1.7.1): e' quella che dice, al
    // giro dopo, che questo file e' di questo libro e di nessun altro. Va
    // scritta qualunque sia il template dell'intestazione, anche vuoto o con
    // un frontmatter suo (vedi conUnaChiave e diChiEIlFile).
    return conLeChiaviDelLibro(md, bookData);
}

// ── Incremental update ────────────────────────────────────────────────────

/**
 * Ogni identita' gia' presente nel file, in uno qualunque dei due formati
 * di marcatore — ed e' tutto il filtro di «cosa c'e' di nuovo», senza
 * tenere da nessuna parte la data dell'ultima sincronizzazione.
 */
function identitaGiaPresenti(fileContent) {
    const nomi = new Set();
    for (const sorgente of [MARCATORE.source, MARCATORE_VECCHIO.source]) {
        const re = new RegExp(sorgente, 'g');
        let m;
        while ((m = re.exec(fileContent)) !== null) nomi.add(m[1]);
    }
    return nomi;
}

/**
 * Vero se questa nota e' gia' nel file, con l'uno o l'altro nome.
 *
 * **E' questo il controllo che impedisce i duplicati**, e guarda tutti due i
 * nomi di proposito: il nome durevole per i blocchi del formato nuovo, il
 * numero per quelli vecchi che la riscrittura non ha ancora toccato (per
 * esempio perche' il server non conosce piu' quel numero). Il ripiego sul
 * numero e' un ponte verso il passato, non una seconda identita': un numero
 * liberato da una cancellazione viene riusato da SQLite, e allora
 * indicherebbe un'altra nota.
 */
function giaPresente(nomi, hl) {
    if (hl.id_durevole && nomi.has(String(hl.id_durevole))) return true;
    return nomi.has(String(hl.id));
}

/**
 * Riscrive i marcatori del formato vecchio (`kolibre-hl:7`) in quello nuovo
 * (`kolibre-hl id:<nome durevole> base:<impronta>`), e **non tocca
 * nient'altro del file**: nemmeno uno spazio.
 *
 * **Perche' esiste.** I marcatori vecchi portano il numero di riga del
 * database, il nuovo porta il nome durevole: sono due nomi diversi per la
 * stessa nota. Un blocco senza nome durevole **non e' raccontabile al
 * server**: l'inventario scarta i blocchi che non hanno quel nome (non si
 * sa di quale nota parlino), quindi quel libro risulterebbe per sempre non
 * in pari nella pagina, e il confronto a tre vie non avrebbe una base da
 * cui partire. Riscrivere il marcatore e' il modo di non chiedere a nessuno
 * di svuotare a mano la cartella delle note.
 *
 * **Non e' questo** che evita il duplicato: quello lo evita `giaPresente`,
 * che riconosce una nota anche dal solo numero. Misurato guastando le due
 * cose: togliendo solo la riscrittura il duplicato non nasce, togliendo
 * tutte due si. Il ripiego sul numero pero' non puo' durare — e' proprio il
 * numero che si muove — ed e' il motivo per cui i marcatori vanno rinnovati
 * adesso che la corrispondenza e' ancora valida.
 *
 * Il numero si traduce in nome durevole con le note che il server ha appena
 * mandato: ogni riga porta tutti due (`id` e `id_durevole`), quindi la
 * corrispondenza e' gia' in mano e non costa una chiamata.
 *
 * **La base che ci scrive e' l'impronta del brano come sta nel file**, non
 * come sta sul server. Vuol dire: «da adesso si misura da qui». Un blocco
 * che avevi gia' corretto a mano non risulta modificato — e se dopo cambia
 * anche sul server, il server vince. L'altra scelta (base dal server)
 * avrebbe reso ogni tua correzione passata un «modificato da te» che non si
 * aggiorna mai piu'. La seconda e' piu' conservativa, la prima e' piu'
 * vicina a quello che hai chiesto: i file che hai li sistemi tu, il plugin
 * riparte da quello che trova.
 *
 * Un marcatore vecchio il cui numero il server non conosce piu' (nota
 * cancellata) resta com'e': non si sa a cosa corrisponda, e inventare un
 * nome sarebbe peggio.
 */
function rinnovaIMarcatori(contenuto, notePerId) {
    const re = new RegExp(MARCATORE_VECCHIO.source, 'g');
    let fuori = '';
    let ultimo = 0;
    let rinnovati = 0;
    let m;
    while ((m = re.exec(contenuto)) !== null) {
        const hl = notePerId.get(String(m[1]));
        fuori += contenuto.slice(ultimo, m.index);
        if (hl && hl.id_durevole) {
            const taglio = contenuto.lastIndexOf('\n***', m.index);
            const pezzo = contenuto.slice(taglio === -1 ? 0 : taglio, m.index + m[0].length);
            // La base candidata e' l'impronta del testo del server: cosi'
            // la doppia interpretazione riconosce il formato giusto anche
            // qui, dove il marcatore vecchio una base non ce l'ha.
            const brano = branoDelBlocco(pezzo, impronta(hl.text));
            const base = impronta(brano === null ? hl.text : brano);
            fuori += `<!-- kolibre-hl id:${hl.id_durevole} base:${base} -->`;
            rinnovati++;
        } else {
            fuori += m[0];
        }
        ultimo = m.index + m[0].length;
    }
    fuori += contenuto.slice(ultimo);
    return { contenuto: fuori, rinnovati };
}

/**
 * Merges new highlights into one section's raw text (everything between its
 * heading line and the next heading / EOF), inserting each new block in
 * page order relative to the highlight blocks already there.
 *
 * Blocks are delimited by a "***" line. A block containing a
 * <!-- kolibre-hl:ID --> marker is a real highlight block (page-sortable);
 * any other block is free-form user content. As long as the section is a
 * *pure* sequence of highlight blocks (nothing hand-written mixed in after
 * the first one), new highlights are inserted at their correct page
 * position. If the user has written something of their own in between
 * highlight blocks, that section falls back to appending new highlights at
 * the end instead — reordering around unknown hand-written content risks
 * corrupting it, appending never does. A leading preamble (anything BEFORE
 * the first highlight block) is always left exactly where it is.
 */
function mergeSectionBlocks(existingSectionText, newHighlights) {
    const rawChunks = existingSectionText.split(/\n\*\*\*\n/).map(c => c.trim()).filter(Boolean);
    const parsed = rawChunks.map(raw => {
        const marcatore = leggiIlMarcatore(raw);
        if (!marcatore) return { kind: 'other', raw };
        const pageMatch = raw.match(PAGE_IN_BLOCK_RE);
        return { kind: 'highlight', id: marcatore.nome, page: pageMatch ? parseInt(pageMatch[1], 10) : Infinity, raw };
    });

    let firstHighlightIdx = parsed.findIndex(p => p.kind === 'highlight');
    if (firstHighlightIdx === -1) firstHighlightIdx = parsed.length;
    const preamble = parsed.slice(0, firstHighlightIdx);
    const rest = parsed.slice(firstHighlightIdx);
    const hasInterleavedOther = rest.some(p => p.kind === 'other');

    const newBlocks = newHighlights.map(hl => ({
        kind: 'highlight',
        id: nomeDurevole(hl),
        page: hl.page || Infinity,
        raw: formatHighlightBlock(hl),
    }));

    const merged = hasInterleavedOther
        ? rest.concat(newBlocks) // can't safely reorder around hand-written content — append only
        : rest.concat(newBlocks).sort((a, b) => a.page - b.page); // stable sort (ES2019+): ties keep original relative order

    const allBlocks = preamble.concat(merged);
    return joinBlocks(allBlocks.map(b => b.raw));
}

/** Every markdown heading line in a file, in document order, with its level and line index. */
function parseHeadingLines(fileContent) {
    const lines = fileContent.split('\n');
    const headings = [];
    for (let i = 0; i < lines.length; i++) {
        const m = lines[i].match(/^(#+)\s+(.*)$/);
        if (m) headings.push({ level: m[1].length, text: m[2].trimEnd(), lineIndex: i });
    }
    return { lines, headings };
}

/**
 * Finds the line index of the heading matching the FULL ancestor chain in
 * `targetPath` — not just the leaf text. Walks the heading list keeping a
 * stack of open ancestors per level (exactly how buildNewFile itself
 * writes them), so two DIFFERENT chapters that happen to share a leaf
 * label (confirmed on a real book: both "1. La Rivoluzione russa" and
 * "2. Trent'anni dopo" have their own child "I." and "IV.") never get
 * confused with each other. Returns -1 if that exact chain doesn't exist.
 * The heading text is compared without wikilinks (senzaWikilink).
 */
function findHeadingByPath(headingList, targetPath) {
    let stack = [];
    for (const h of headingList) {
        stack = stack.slice(0, h.level - 1);
        // Un titolo corrisponde dopo aver tolto i wikilink (`[[a|b]]` -> «b»,
        // `[[a]]` -> «a»): come nel rifacimento.
        stack[h.level - 1] = senzaWikilink(h.text);
        if (h.level === targetPath.length && targetPath.every((t, i) => stack[i] === t)) {
            return h.lineIndex;
        }
    }
    return -1;
}

/** First line index at or after `headingLineIdx + 1` whose heading level is <= `level` (i.e. where that heading's own content ends), or EOF. */
function findSectionEnd(lines, headingLineIdx, level) {
    for (let i = headingLineIdx + 1; i < lines.length; i++) {
        const m = lines[i].match(/^(#+)\s/);
        if (m && m[1].length <= level) return i;
    }
    return lines.length;
}

/**
 * Applies mergeSectionBlocks to the right slice of the WHOLE file for one
 * section (its chain of titles: the index branch, or the reader's label
 * alone, see sezioniDelLibro). Finds the LONGEST already-existing ancestor prefix
 * of `headings` (by full chain, see findHeadingByPath) rather than just
 * looking for the exact leaf: a partial match gets only the missing
 * deeper levels inserted right after that ancestor's own existing content
 * (never blindly appended at EOF when the ancestor already exists — doing
 * that used to recreate the exact "repeated parent heading" bug on every
 * incremental update instead of just on the very first build). No match
 * at all falls back to creating the whole chain fresh at EOF, as before.
 */
function insertSection(fileContent, headings, newHighlights) {
    if (!newHighlights.length) return fileContent;
    const { lines, headings: headingList } = parseHeadingLines(fileContent);

    let matchLevel = 0;
    let matchLineIdx = -1;
    for (let lvl = headings.length; lvl >= 1; lvl--) {
        const idx = findHeadingByPath(headingList, headings.slice(0, lvl));
        if (idx !== -1) {
            matchLevel = lvl;
            matchLineIdx = idx;
            break;
        }
    }

    if (matchLevel === headings.length) {
        const sectionEndIdx = findSectionEnd(lines, matchLineIdx, matchLevel);
        const before = lines.slice(0, matchLineIdx + 1).join('\n');
        const sectionText = lines.slice(matchLineIdx + 1, sectionEndIdx).join('\n');
        const after = lines.slice(sectionEndIdx).join('\n');
        const mergedSection = mergeSectionBlocks(sectionText, newHighlights);
        const content = before + '\n\n' + mergedSection + '\n\n' + (after || '');
        return content.replace(/\n{3,}/g, '\n\n\n').trimEnd() + '\n';
    }

    let addition = '';
    for (let lvl = matchLevel; lvl < headings.length; lvl++) {
        addition += cancelletti(lvl + 1) + ' ' + headings[lvl] + '\n\n';
    }
    addition += joinBlocks(newHighlights.map(formatHighlightBlock));

    // «In fondo» vuol dire prima della sezione «Scritto a mano, da
    // ricollocare», se c'e': quella resta l'ultima, e il rifacimento dopo la
    // ritrova intera (vedi rifaiIlFile). Un titolo di capitolo nuovo messo
    // dopo di lei ci finirebbe dentro.
    // E una catena dell'indice va anche prima della raccolta delle note senza
    // voce, che sta in fondo.
    const titoliR = titoliDaRicollocare();
    const raccolta = titoliDellaRaccolta();
    const fineDelle = (l) => {
        const m = l.match(/^(#+)[ \t]+(.*?)[ \t\r]*$/);
        return m && (titoliR.has(m[2]) || (m[1].length === 1 && raccolta.has(m[2]) && !raccolta.has(headings[0])));
    };
    let fineUtile = lines.findIndex(fineDelle);
    if (fineUtile === -1) fineUtile = lines.length;
    const insertAt = matchLevel === 0 ? fineUtile : findSectionEnd(lines, matchLineIdx, matchLevel);
    const before = lines.slice(0, insertAt).join('\n');
    const after = lines.slice(insertAt).join('\n');
    const content = before.trimEnd() + '\n\n' + addition + '\n\n' + after;
    return content.replace(/\n{3,}/g, '\n\n\n').trimEnd() + '\n';
}


/**
 * Aggiunge a un file che esiste solo le note che non ci sono gia'.
 *
 * `bookData.highlights` deve arrivare **gia' privato delle note da non
 * rimettere** (vedi `noteDaScrivere`): qui non si ricontrolla, perche' lo
 * stesso elenco serve anche a decidere se un file va creato, e due filtri
 * in due posti diversi sono due filtri che un giorno divergono.
 */
function mergeHighlights(existingContent, bookData) {
    // La ripulitura dei duplicati lasciati dal vecchio difetto del marcatore
    // e' stata tolta dopo essere girata su tutto il vault: girava a ogni
    // sync di ogni nota per un lavoro da fare una volta sola.

    // Prima di tutto i marcatori del formato vecchio diventano nuovi: da
    // qui in poi il file parla di nomi durevoli, e il filtro qui sotto
    // riconosce come «gia' importata» una nota che c'e' davvero.
    const notePerId = new Map(bookData.highlights.map(hl => [String(hl.id), hl]));
    const rinnovo = rinnovaIMarcatori(existingContent, notePerId);
    const contenuto = rinnovo.contenuto;

    const presenti = identitaGiaPresenti(contenuto);
    const trulyNew = bookData.highlights.filter(hl => !giaPresente(presenti, hl));
    if (trulyNew.length === 0) {
        // Anche senza niente di nuovo il file puo' essere cambiato: i
        // marcatori rinnovati vanno salvati, altrimenti si rifa' lo stesso
        // lavoro al giro dopo.
        return { content: contenuto, added: 0, rinnovati: rinnovo.rinnovati };
    }

    // **Bastano le nuove.** Ogni nota va sotto la sua catena dell'indice (o
    // sotto la sua etichetta, se non ha una voce); se la catena non c'e'
    // ancora nel file, insertSection la aggiunge: i livelli che mancano dopo
    // l'antenato piu' lungo che c'e', o tutta in fondo (prima di «da
    // ricollocare»). Le sezioni si lavorano nell'ordine dell'indice.
    let content = contenuto;
    for (const section of sezioniDelLibro(trulyNew, bookData.indice)) {
        if (!section.note.length) continue;
        content = insertSection(content, section.catena, section.note);
    }
    return { content, added: trulyNew.length, rinnovati: rinnovo.rinnovati };
}

// ── Il racconto, e le istruzioni ──────────────────────────────────────────
//
// **Perche' il plugin racconta.** Il server non puo' guardare nel vault, e
// non puo' scrivere dentro: sincronizza il plugin, quando glielo chiedi tu.
// Allora com'e' che la pagina di Kolibre sa com'e' la situazione? Perche' il
// plugin **racconta**: per ogni blocco dice di quale nota parla e le due
// impronte. Il server se lo scrive con la data e da quello ricava gli stati.
//
// **E' una fotografia, non uno specchio**, e la differenza non e'
// accademica: un registro di «cosa dovrebbe esserci» che non guarda il
// disco e' precisamente la cosa che ha messo 21 libri in doppia copia sul
// Kindle. Un racconto nuovo sostituisce il vecchio, quindi un file che
// cancelli torna «non creato» — che e' la verita'.
//
// **E le istruzioni sono la strada di ritorno.** Quello che scegli nella
// pagina (non mandare questo libro, rifallo da zero, in questo conflitto
// vince Kolibre) non puo' essere eseguito dal server: torna qui nella
// risposta al racconto, e lo esegue il plugin. Finche' non e' passato, la
// pagina lo dice: «in attesa».

/**
 * Cosa raccontare di un file del vault.
 *
 * Un blocco col marcatore del formato vecchio **non si racconta**: non
 * porta il nome durevole, quindi non si sa di quale nota parli, e il server
 * lo scarterebbe. Si conta fra i `muti` e lo rinnova l'importazione.
 *
 * `testo_attuale` si manda **solo** per i blocchi dove le due impronte non
 * corrispondono: serve alla pagina per mostrare i due testi affiancati, e
 * mandare il testo di milleduecento blocchi a ogni sincronizzazione per poi
 * non guardarlo sarebbe sprecato.
 */
function inventarioDelFile(percorso, contenuto) {
    const blocchi = [];
    let muti = 0;
    const re = new RegExp(MARCATORE.source, 'g');
    let m;
    while ((m = re.exec(contenuto)) !== null) {
        const nome = m[1];
        const base = m[2] || null;
        const taglio = contenuto.lastIndexOf('\n***', m.index);
        const pezzo = contenuto.slice(taglio === -1 ? 0 : taglio, m.index + m[0].length);
        const attuale = improntaAttuale(pezzo, base);
        const blocco = { id_durevole: nome, impronta_base: base, impronta_attuale: attuale };
        if (attuale !== base) blocco.testo_attuale = branoDelBlocco(pezzo, base);
        blocchi.push(blocco);
    }
    const vecchi = new RegExp(MARCATORE_VECCHIO.source, 'g');
    while (vecchi.exec(contenuto) !== null) muti++;
    return { percorso, blocchi, muti };
}

/**
 * Il blocco riscritto con il testo del server, tenendo quello che hai
 * scritto **sotto** il marcatore.
 *
 * Non si riscrive tutto il pezzo: sopra la riga di metadati ci possono
 * stare le intestazioni dei capitoli, e sotto il marcatore ci sei tu. Si
 * sostituisce solo quello che sta in mezzo, che e' esattamente la parte di
 * Kolibre.
 *
 * `null` se il pezzo non ha la forma attesa — e allora non si tocca niente.
 */
function riscriviIlBlocco(pezzo, hl) {
    const m = leggiIlMarcatore(pezzo);
    if (!m) return null;
    const righeMeta = [...pezzo.matchAll(RIGA_META)];
    if (!righeMeta.length) return null;
    const ultima = righeMeta[righeMeta.length - 1];
    const fineMarcatore = pezzo.indexOf(m.intero) + m.intero.length;
    return pezzo.slice(0, ultima.index) + formatHighlightBlock(hl) + pezzo.slice(fineMarcatore);
}

/**
 * Sposta la base del marcatore su quello che c'e' adesso nel file, senza
 * toccare una virgola del testo.
 *
 * E' il «vince il mio»: da quel momento il brano del vault **e'** la base,
 * quindi non risulta piu' cambiato da te e il conflitto non si ripresenta a
 * ogni sincronizzazione. Senza questo, scegliere «tengo il mio» non avrebbe
 * nessun effetto duraturo: la pagina lo richiederebbe ogni volta.
 */
function spostaLaBase(pezzo) {
    const m = leggiIlMarcatore(pezzo);
    if (!m) return null;
    const brano = branoDelBlocco(pezzo, m.base);
    if (brano === null) return null;
    return pezzo.replace(m.intero, `<!-- kolibre-hl id:${m.nome} base:${impronta(brano)} -->`);
}

/**
 * Esegue le scelte fatte nella pagina sui conflitti di questo file.
 *
 * Ritorna il contenuto nuovo e i nomi delle note su cui ha davvero agito:
 * sono quelli che il plugin **dichiara** al server, e solo allora
 * l'istruzione si spegne. Una nota che questo file non contiene non viene
 * dichiarata — la dichiarera' il file che la contiene.
 */
function applicaLeScelte(contenuto, scelte, notePerNome) {
    const re = new RegExp(MARCATORE.source, 'g');
    let fuori = '';
    let ultimo = 0;
    const risolti = [];
    let m;
    while ((m = re.exec(contenuto)) !== null) {
        const nome = m[1];
        const scelta = scelte.get(nome);
        if (!scelta) continue;
        const fine = m.index + m[0].length;
        const taglio = contenuto.lastIndexOf('\n***', m.index);
        const inizioPezzo = taglio === -1 ? 0 : taglio;
        // Due blocchi non si possono sovrapporre; se accadesse (un file
        // rimaneggiato in modi imprevisti) si lascia stare il secondo
        // invece di scrivere a caso.
        if (inizioPezzo < ultimo) continue;
        const pezzo = contenuto.slice(inizioPezzo, fine);
        let nuovo = null;
        if (scelta === 'kolibre') {
            const hl = notePerNome.get(nome);
            if (hl) nuovo = riscriviIlBlocco(pezzo, hl);
        } else if (scelta === 'mio') {
            nuovo = spostaLaBase(pezzo);
        }
        if (nuovo === null) continue;
        fuori += contenuto.slice(ultimo, inizioPezzo) + nuovo;
        ultimo = fine;
        // Dichiarata anche se il testo non e' cambiato di una virgola: la
        // scelta e' stata eseguita, e lasciarla accesa la farebbe
        // riproporre all'infinito.
        risolti.push(nome);
    }
    fuori += contenuto.slice(ultimo);
    return { contenuto: fuori, risolti };
}

/**
 * Riporta nel vault i brani cambiati **solo in Kolibre**.
 *
 * E' il terzo dei quattro casi del confronto a tre vie, quello che «si
 * risolve da se'»: la base e quello che c'e' nel file sono uguali (tu non
 * hai toccato niente) e il server ha un brano diverso (una
 * risincronizzazione dal lettore ha allungato l'evidenziazione, o l'hai
 * corretta dal browser). Allora si riscrive quel blocco col testo nuovo e
 * si sposta la base.
 *
 * **Perche' serviva scriverlo.** «Si risolve da se'» non vuol dire che
 * succede da solo: il 05/11/2026 non lo faceva nessuno — il plugin salta le
 * note che trova gia' nel file (e' il filtro che evita i duplicati), e il
 * server diceva che il libro era «in pari». Due pezzi che si aspettavano a
 * vicenda, e in mezzo un brano vecchio che non si aggiornava mai.
 *
 * **Non tocca niente di tuo.** Se il brano nel file non corrisponde alla
 * base, vuol dire che ci hai messo mano: quello e' un conflitto (se e'
 * cambiato anche in Kolibre) o una tua modifica da rispettare, e in nessuno
 * dei due casi si riscrive. Un blocco senza base si lascia stare, perche'
 * non si puo' dire chi ha cambiato cosa.
 */
function riportaIBlocchiCambiati(contenuto, notePerNome, daLasciare = new Set()) {
    const re = new RegExp(MARCATORE.source, 'g');
    let fuori = '';
    let ultimo = 0;
    const riportati = [];
    let m;
    while ((m = re.exec(contenuto)) !== null) {
        const nome = m[1];
        const base = m[2] || null;
        const hl = notePerNome.get(nome);
        if (!base || !hl) continue;
        if (daLasciare.has(nome)) continue;          // «vince il mio» appena scelto
        if (impronta(hl.text) === base) continue;   // il server non e' cambiato

        const fine = m.index + m[0].length;
        const taglio = contenuto.lastIndexOf('\n***', m.index);
        const inizioPezzo = taglio === -1 ? 0 : taglio;
        if (inizioPezzo < ultimo) continue;
        const pezzo = contenuto.slice(inizioPezzo, fine);
        if (improntaAttuale(pezzo, base) !== base) continue;   // ci hai messo mano tu

        const nuovo = riscriviIlBlocco(pezzo, hl);
        if (nuovo === null) continue;
        fuori += contenuto.slice(ultimo, inizioPezzo) + nuovo;
        ultimo = fine;
        riportati.push(nome);
    }
    fuori += contenuto.slice(ultimo);
    return { contenuto: fuori, riportati };
}

/**
 * Le note di un libro che si possono scrivere, cioe' tutte tranne quelle che
 * **hai togliato tu**.
 *
 * `nonRimettere` arriva dal server nelle istruzioni: sono le note che quel
 * vault ha ricevuto almeno una volta e che adesso non ci sono piu'. Il
 * server le sa perche' tiene un registro delle consegne, che il plugin
 * riempie semplicemente raccontando (vedi models.NotaConsegnata).
 *
 * **Una regola sola copre due casi.** Una nota togliata da dentro un file
 * che resta non si rimette. E un file cancellato non si ricrea, perche'
 * togliendo queste note **non resta niente da scriverci** — e un file senza
 * niente da scrivere non si crea. Se invece fra le note del libro ce n'e'
 * una mai consegnata, il file nasce con dentro solo quella: scelta
 * del 06/11/2026, «se dall'ultimo sync non ci sono nuove note da aggiungere
 * sono fatti miei se ho deciso di eliminarlo».
 */
/**
 * «Ricrea da zero» (7.9, Obsidian 1.7.2): quali libri, fra le richieste che
 * il server manda nelle istruzioni (`ricrea`), questo vault non ha ancora
 * eseguito.
 *
 * Il server non spegne la richiesta quando un vault l'ha eseguita: una
 * persona puo' avere piu' vault, e ognuno deve eseguirla. Allora ogni vault
 * ricorda nelle sue impostazioni l'ultimo numero eseguito
 * (`ultimaRicreazione`), e qui si prendono solo quelle con un numero piu'
 * alto. `book_id` nullo vuol dire tutti i libri.
 *
 * Torna `{ tutti, libri, ultimo }`: `libri` sono gli id come stringhe,
 * `ultimo` il numero da ricordare dopo averle eseguite (uguale a `ultima` se
 * non c'e' niente di nuovo).
 */
function ricreazioniDaEseguire(richieste, ultima) {
    const gia = Number(ultima) || 0;
    const esito = { tutti: false, libri: new Set(), ultimo: gia };
    for (const r of (Array.isArray(richieste) ? richieste : [])) {
        const numero = Number(r && r.numero);
        if (!Number.isInteger(numero) || numero <= gia) continue;
        if (r.book_id === null || r.book_id === undefined) esito.tutti = true;
        else esito.libri.add(String(r.book_id));
        esito.ultimo = Math.max(esito.ultimo, numero);
    }
    return esito;
}

function noteDaScrivere(highlights, nonRimettere) {
    if (!nonRimettere || !nonRimettere.size) return highlights;
    return highlights.filter(hl => !nonRimettere.has(nomeDurevole(hl)));
}


/** Chiave del libro → autore, per i libri di questa esportazione. */
function autoriDeiLibri(books) {
    const autori = new Map();
    for (const b of Object.values(books)) {
        const chiave = valoreDellaChiave(b);
        if (chiave !== null && b.author) autori.set(chiave, b.author);
    }
    return autori;
}

/** Un file appena creato entra nell'indice, per il resto del giro. */
function registraNellIndice(indice, bookData, filename) {
    const chiave = valoreDellaChiave(bookData);
    if (!indice || chiave === null) return;
    if (!indice.has(chiave)) indice.set(chiave, []);
    indice.get(chiave).push(filename);
}

// ── Il rifacimento ────────────────────────────────────────────────────────
//
// **Il principio, uno solo** (Q20d, scelta (ii), 03/12/2026): il rifacimento
// rigenera solo quello che e' identico a cio' che Kolibre aveva scritto.
// Tutto cio' che e' stato modificato, anche di un carattere, resta com'e' nel
// file. Se non ha piu' un posto, finisce in «Scritto a mano, da
// ricollocare». Non si butta mai.
//
// Fino al 03/12/2026 il rifacimento (l'istruzione `rifai` della pagina e
// «Reimporta tutto») riscriveva il file da zero con `buildNewFile`, cioe'
// dalle sole note del server: il testo in testa, quello sotto i marcatori,
// fra due blocchi e in fondo sparivano tutti.
//
// **«Identico a cio' che Kolibre aveva scritto» poggia solo su quello che il
// plugin sa di aver scritto**, parte per parte di quello che genera:
//
//   - il brano di un blocco: l'impronta `base:` del marcatore e' l'impronta
//     del brano come Kolibre l'ha scritto. Se il brano nel file ha ancora
//     quell'impronta, si rigenera col testo del server (rigeneraIlBrano);
//     se no il blocco resta byte per byte;
//   - la riga che apre il blocco (`*Highlight … 🗓 … 🔗 Kolibre…*`) e la
//     nota del lettore (`*✍🏻 Note:*`): il plugin non ne tiene un'impronta.
//     Si potrebbero confrontare con quello che scriverebbe adesso, ma una
//     differenza non dice chi ha cambiato (tu, o il server: un link in forma
//     nuova, un dispositivo rinominato). Allora **restano come sono**: se
//     sono identiche a quelle di Kolibre, rigenerarle darebbe gli stessi
//     byte; se non lo sono, non si sa, e nel dubbio si tiene;
//   - il marcatore: e' di Kolibre, e si riscrive con la base nuova quando il
//     brano si rigenera;
//   - il separatore `***` e le righe vuote fra un pezzo e l'altro: il `***`
//     sotto un marcatore viaggia col suo blocco (e' dentro il pezzo che si
//     sposta); le righe vuote fra i pezzi sono impaginazione di Kolibre e si
//     rifanno (una riga vuota fra un pezzo e l'altro);
//   - l'intestazione: il modello (`bookHeaderTemplate`) applicato ai dati
//     del libro, con `{{date}}` e `{{year}}` che valgono qualunque data. Se
//     coincide, rigenerarla darebbe gli stessi byte; se no e' «modificata a
//     mano, lasciata», e lo dice il riepilogo. In tutti e due i casi resta in
//     testa com'e'. Le chiavi `kolibre_libro`/`kolibre_autore` del
//     frontmatter si riscrivono; le altre righe del frontmatter restano.
//
//   - i titoli dei capitoli (Q22, modello (P); Q24, 04/12/2026): **si
//     rigenerano sempre dall'indice dell'EPUB** (vedi sezioniDelLibro), al
//     livello, nell'ordine e col testo dell'indice, anche se nel file erano
//     stati modificati (un wikilink, un titolo della forma vecchia, uno
//     scritto a mano). Lo ha deciso chi usa Kolibre: i titoli si possono
//     riformattare, anche perdendone qualcuno, purche' le note non cambino.
//     Un titolo del file **corrisponde a una voce** se ci corrisponde dopo
//     aver tolto i wikilink (`[[a|b]]` → «b», `[[a]]` → «a»); fra due voci
//     col titolo uguale si preferisce quella con la stessa catena di titoli
//     sopra. Il testo scritto a mano sotto un titolo (prima del primo blocco,
//     e che non e' un blocco) resta sotto la sua voce. Un titolo che non
//     corrisponde a nessuna voce **sparisce**: non va mai in «da
//     ricollocare»; ci va solo il testo che aveva sotto, se c'era, con la
//     riga che dice da quale titolo veniva. I blocchi vanno ciascuno sotto la
//     sua voce, in ordine di pagina (a pari pagina, l'ordine del file).
//
//   - la raccolta delle note senza voce e le etichette del lettore (Q22):
//     come prima. Abbinate per testo senza wikilink, restano col testo del
//     file; rimaste senza note, si tolgono se identiche a come Kolibre le
//     scrive (`#` la raccolta, `##` sotto di lei l'etichetta, niente
//     wikilink) e senza niente sotto; altrimenti vanno in «da ricollocare»
//     col testo che avevano sotto.

/** Il testo di un titolo senza i wikilink: `[[a|b]]` → «b», `[[a]]` → «a». */
function senzaWikilink(testo) {
    return String(testo)
        .replace(/\[\[([^\]|]*)\|([^\]]*)\]\]/g, '$2')
        .replace(/\[\[([^\]]*)\]\]/g, '$1')
        .trim();
}

/** Toglie le righe vuote in fondo, e solo quelle: gli spazi in fondo all'ultima riga piena restano. */
function senzaRigheVuoteInFondo(testo) {
    const righe = testo.split('\n');
    while (righe.length && righe[righe.length - 1].trim() === '') righe.pop();
    return righe.join('\n');
}

const SEGNO_DATA = '\u0000D\u0000';
const SEGNO_ANNO = '\u0000Y\u0000';

/** Una riga del modello dell'intestazione come espressione: data e anno valgono qualunque valore di quella forma. */
function rigaDelModello(riga) {
    const esc = riga.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
        .split(SEGNO_DATA).join('[0-9][0-9./\\- ]*[0-9]')
        .split(SEGNO_ANNO).join('[0-9]{4}');
    return new RegExp(`^${esc}[ \\t\\r]*$`);
}

/**
 * Il modello dell'intestazione, come lo scrive buildNewFile: le righe del
 * suo frontmatter (se il modello ne ha uno) e le righe del corpo.
 */
function modelloDellIntestazione(settings, bookData, filenameBase) {
    const template = (settings && settings.bookHeaderTemplate != null)
        ? settings.bookHeaderTemplate
        : DEFAULT_BOOK_HEADER;
    if (!template.trim()) return { fm: [], corpo: [] };
    const segnato = template
        .replace(/\{\{\s*date\s*\}\}/gi, SEGNO_DATA)
        .replace(/\{\{\s*year\s*\}\}/gi, SEGNO_ANNO);
    const testo = applyHeaderTemplate(segnato, bookData, filenameBase);
    const fm = testo.match(FRONTMATTER);
    const righeFm = fm && fm[1] ? fm[1].split(/\r?\n/) : [];
    const corpo = fm ? testo.slice(fm[0].length) : testo;
    const righeCorpo = corpo.trim() ? senzaRigheVuoteInFondo(corpo).split('\n') : [];
    return { fm: righeFm.map(rigaDelModello), corpo: righeCorpo.map(rigaDelModello) };
}

/** I titoli che la sezione «da ricollocare» puo' avere: in tutte e due le lingue del plugin. */
function titoliDaRicollocare() {
    return new Set([IT['obsidian.ricollocare.title'], EN['obsidian.ricollocare.title']]);
}

/** Dove comincia la sezione «Scritto a mano, da ricollocare» (la riga del suo titolo), o -1. */
function inizioDaRicollocare(testo) {
    const titoli = titoliDaRicollocare();
    const re = /^#+[ \t]+(.*?)[ \t\r]*$/gm;
    let m;
    while ((m = re.exec(testo)) !== null) {
        if (titoli.has(m[1])) return m.index;
    }
    return -1;
}

/**
 * Il corpo di un file diviso in pezzi: la testa, poi titoli e blocchi in
 * ordine.
 *
 * - un **titolo** e' la sua riga piu' il testo che ha sotto, fino al pezzo
 *   dopo;
 * - un **blocco** comincia dalla sua riga di metadati (l'ultima prima del
 *   marcatore, dopo il pezzo precedente) e va fino al pezzo dopo: parte di
 *   Kolibre, marcatore, e tutto quello che sta sotto il marcatore (li'
 *   scrivi tu), `***` compreso. Un blocco senza riga di metadati (tolta a
 *   mano) comincia dopo il `***` del blocco precedente, se c'e'.
 */
function pezziDelCorpo(corpo) {
    const eventi = [];
    const reT = /^(#+)[ \t]+(.*)$/gm;
    let m;
    while ((m = reT.exec(corpo)) !== null) {
        eventi.push({ tipo: 'titolo', pos: m.index, fine: m.index + m[0].length,
                      livello: m[1].length, testo: m[2].trimEnd() });
    }
    const reM = new RegExp(`${MARCATORE.source}|${MARCATORE_VECCHIO.source}`, 'g');
    while ((m = reM.exec(corpo)) !== null) {
        eventi.push({ tipo: 'blocco', pos: m.index, fine: m.index + m[0].length,
                      nome: m[1] !== undefined ? m[1] : m[3] });
    }
    eventi.sort((a, b) => a.pos - b.pos);

    const pezzi = [];
    let confine = 0;
    for (const e of eventi) {
        if (e.tipo === 'titolo') {
            pezzi.push({ ...e, inizio: e.pos });
        } else {
            const zona = corpo.slice(confine, e.pos);
            const righeMeta = [...zona.matchAll(RIGA_META)];
            let inizio;
            if (righeMeta.length) {
                inizio = confine + righeMeta[righeMeta.length - 1].index;
            } else {
                const sep = zona.match(/^[ \t]*\*\*\*[ \t\r]*$/m);
                inizio = confine + (sep ? sep.index + sep[0].length : 0);
                while (inizio < e.pos && /\s/.test(corpo[inizio])) inizio++;
            }
            pezzi.push({ ...e, inizio });
        }
        confine = e.fine;
    }
    for (let i = 0; i < pezzi.length; i++) {
        const fine = i + 1 < pezzi.length ? pezzi[i + 1].inizio : corpo.length;
        pezzi[i].testoIntero = senzaRigheVuoteInFondo(corpo.slice(pezzi[i].inizio, fine));
    }
    return { fineTesta: pezzi.length ? pezzi[0].inizio : corpo.length, pezzi };
}

/**
 * Il blocco col brano rigenerato dal server, **se e solo se il brano e'
 * ancora quello che Kolibre aveva scritto** (impronta uguale alla base).
 * Cambiano il brano e il marcatore; la riga di metadati, la nota del lettore
 * e tutto quello che sta sotto il marcatore restano byte per byte.
 *
 * `null` se il blocco e' stato modificato (o non si sa: niente base, brano
 * illeggibile, niente riga di metadati): allora resta com'e'.
 */
function rigeneraIlBrano(pezzo, hl) {
    const m = leggiIlMarcatore(pezzo);
    if (!m || !m.base) return null;
    const posMarcatore = pezzo.indexOf(m.intero);
    const sopra = pezzo.slice(0, posMarcatore);
    const righeMeta = [...sopra.matchAll(RIGA_META)];
    if (!righeMeta.length) return null;
    const brano = branoDelBlocco(pezzo, m.base);
    if (brano === null || impronta(brano) !== m.base) return null;
    const ultima = righeMeta[righeMeta.length - 1];
    const zona = sopra.slice(ultima.index + ultima[0].length);
    const posNota = zona.search(INIZIO_NOTA);
    const nota = posNota === -1 ? '' : zona.slice(posNota).replace(/\s+$/, '');
    const testo = (hl.text || '').replace(/\r\n/g, '\n').replace(/\n{3,}/g, '\n\n').trim();
    const kolibre = `${ultima[0]}\n\n${testo}\n${nota ? `${nota}\n` : ''}\n${marcatoreDi(hl)}`;
    return pezzo.slice(0, ultima.index) + kolibre + pezzo.slice(posMarcatore + m.intero.length);
}

/** Vero se sotto il marcatore non c'e' niente oltre al separatore di Kolibre. */
function codaVuota(pezzo) {
    const m = leggiIlMarcatore(pezzo);
    if (!m) return false;
    const coda = pezzo.slice(pezzo.indexOf(m.intero) + m.intero.length);
    return coda.replace(/^[ \t]*\*\*\*[ \t\r]*$/gm, '').trim() === '';
}

/**
 * Il rifacimento di un file che c'e' gia', col principio qui sopra.
 *
 * `bookData.highlights` sono le note da mettere nel file. `opzioni.daLasciare`
 * sono i nomi delle note da non rigenerare comunque (un «vince il mio» appena
 * eseguito: la base e' stata spostata sul testo del vault, e rigenerarlo dal
 * server lo annullerebbe).
 *
 * Torna `{ contenuto, conti }`; i conti dicono al riepilogo che cosa e' stato
 * rigenerato, lasciato, aggiunto, spostato.
 */
function rifaiIlFile(contenuto, bookData, settings, filenameBase, opzioni = {}) {
    const daLasciare = opzioni.daLasciare || new Set();
    const note = [...(bookData.highlights || [])]
        .sort((a, b) => (a.page || Infinity) - (b.page || Infinity));
    const conti = { rigenerati: 0, lasciati: 0, nuovi: 0, ricollocati: 0,
                    doppioniTolti: 0, giaDaRicollocare: 0, intestazioneLasciata: false,
                    titoliRicollocati: 0, titoliDiAltroLivello: 0, titoliNuovi: 0, titoliTolti: 0,
                    titoliRiscritti: 0, testiSottoRicollocati: 0 };

    // Il frontmatter resta com'e'; le chiavi di Kolibre si riscrivono in fondo.
    const fm = contenuto.match(FRONTMATTER);
    const testoFm = fm ? fm[0] : '';
    const righeFm = fm && fm[1] ? fm[1].split(/\r?\n/) : [];
    let corpo = contenuto.slice(testoFm.length);

    // La sezione «da ricollocare» di un rifacimento precedente: resta intera,
    // in fondo, e non si rilegge (le note che ci stanno sono gia' nel file).
    const inizioR = inizioDaRicollocare(corpo);
    const sezioneR = inizioR === -1 ? '' : senzaRigheVuoteInFondo(corpo.slice(inizioR));
    if (inizioR !== -1) corpo = corpo.slice(0, inizioR);
    const giaInR = identitaGiaPresenti(sezioneR);

    // L'intestazione: le prime righe, tante quante ne ha il modello. Ci si
    // ferma prima se una riga e' un titolo, una riga di metadati o un
    // marcatore che il modello non prevede.
    const modello = modelloDellIntestazione(settings, bookData, filenameBase);
    const righe = corpo.split('\n');
    let r = 0;
    while (r < modello.corpo.length && r < righe.length) {
        const riga = righe[r];
        const struttura = /^#+[ \t]/.test(riga) || /^\*.*🗓/.test(riga)
            || MARCATORE.test(riga) || MARCATORE_VECCHIO.test(riga);
        if (struttura && !modello.corpo[r].test(riga)) break;
        r++;
    }
    const intatta = r === modello.corpo.length
        && righe.slice(0, r).every((x, i) => modello.corpo[i].test(x))
        && modello.fm.every(re => righeFm.some(x => re.test(x)));
    conti.intestazioneLasciata = !intatta;
    const dopoIntestazione = r ? righe.slice(0, r).join('\n').length : 0;
    const resto = corpo.slice(dopoIntestazione);
    const { fineTesta, pezzi } = pezziDelCorpo(resto);
    // Intestazione e testo in testa restano in testa, com'erano.
    const testa = senzaRigheVuoteInFondo(corpo.slice(0, dopoIntestazione + fineTesta));

    const perNome = new Map();
    for (const hl of note) {
        perNome.set(nomeDurevole(hl), hl);
        if (!perNome.has(String(hl.id))) perNome.set(String(hl.id), hl);
    }

    // I pezzi del file, in ordine: i titoli si mettono da parte (si
    // abbinano alle voci piu' sotto), i blocchi si rigenerano o restano.
    const titoliDelFile = [];
    const blocchiDi = new Map();
    const daRicollocare = [];   // { posto, testo }: in fondo, nell'ordine del file
    // Le note da mettere: prima quelle col blocco nel file, nell'ordine del
    // file (a pari pagina resta quello), poi le nuove.
    const daMettere = [];
    const visti = new Set();
    let pila = [];
    const dove = () => {
        const p = pila.filter(x => x !== undefined);
        return p.length ? t('obsidian.ricollocare.under', { titolo: p[p.length - 1] })
                        : t('obsidian.ricollocare.top');
    };
    pezzi.forEach((p, posto) => {
        if (p.tipo === 'titolo') {
            pila = pila.slice(0, p.livello - 1);
            const dovEra = dove();
            pila[p.livello - 1] = senzaWikilink(p.testo);
            titoliDelFile.push({ posto, livello: p.livello, testo: p.testo, intero: p.testoIntero,
                                 nudo: senzaWikilink(p.testo), catena: pila.filter(x => x !== undefined), dovEra });
            return;
        }
        const hl = perNome.get(p.nome);
        if (!hl) {
            daRicollocare.push({ posto, testo: `${t('obsidian.ricollocare.origin_block', { id: p.nome, dove: dove() })}\n\n${p.testoIntero}` });
            return;
        }
        const nome = nomeDurevole(hl);
        const rigenerato = daLasciare.has(nome) ? null : rigeneraIlBrano(p.testoIntero, hl);
        if (visti.has(nome)) {
            // Un secondo blocco della stessa nota. Se e' tutto di Kolibre
            // (brano intatto, niente sotto il marcatore) e' una copia che
            // Kolibre scrive una volta sola; altrimenti c'e' del tuo.
            if (rigenerato !== null && codaVuota(p.testoIntero)) { conti.doppioniTolti++; return; }
            daRicollocare.push({ posto, testo: `${t('obsidian.ricollocare.origin_duplicate_block', { id: nome, dove: dove() })}\n\n${p.testoIntero}` });
            return;
        }
        visti.add(nome);
        daMettere.push(hl);
        if (rigenerato !== null) conti.rigenerati++; else conti.lasciati++;
        blocchiDi.set(nome, rigenerato !== null ? rigenerato : p.testoIntero);
    });

    // Le nuove (non quelle il cui blocco sta gia' in «da ricollocare»).
    for (const hl of note) {
        const nome = nomeDurevole(hl);
        if (visti.has(nome)) continue;
        if (giaInR.has(nome) || giaInR.has(String(hl.id))) { conti.giaDaRicollocare++; continue; }
        visti.add(nome);
        conti.nuovi++;
        blocchiDi.set(nome, `${formatHighlightBlock(hl)}\n\n***`);
        daMettere.push(hl);
    }

    // Le sezioni dall'indice, e i titoli del file abbinati alle voci: prima
    // chi ha anche la stessa catena di titoli sopra, poi gli altri per
    // testo, nell'ordine del file.
    const sezioni = sezioniDelLibro(daMettere, bookData.indice);
    const perTitolo = new Map();
    for (const sez of sezioni) {
        if (!perTitolo.has(sez.titolo)) perTitolo.set(sez.titolo, []);
        perTitolo.get(sez.titolo).push(sez);
    }
    const stessaCatena = (a, b) => a.length === b.length && a.every((x, i) => x === b[i]);
    for (const giro of [true, false]) {
        for (const tf of titoliDelFile) {
            if (tf.sezione) continue;
            const libere = (perTitolo.get(tf.nudo) || []).filter(sz => !sz.dalFile);
            const sez = giro ? libere.find(sz => stessaCatena(sz.catena, tf.catena)) : libere[0];
            if (sez) { sez.dalFile = tf; tf.sezione = sez; }
        }
    }
    // I titoli rimasti senza una sezione.
    const raccolte = titoliDellaRaccolta();
    for (const tf of titoliDelFile) {
        if (tf.sezione) continue;
        const a = tf.intero.indexOf('\n');
        const sotto = a === -1 ? '' : tf.intero.slice(a);
        const dellaRaccolta = (tf.livello === 1 && raccolte.has(tf.nudo))
            || (tf.catena.length === 2 && raccolte.has(tf.catena[0]));
        if (!dellaRaccolta) {
            // Un titolo di capitolo (Q24): sparisce. Il testo che aveva sotto,
            // se c'era, va in «da ricollocare» con la riga che dice da dove
            // veniva; il titolo da solo non si conserva.
            if (sotto.trim() === '') { conti.titoliTolti++; continue; }
            daRicollocare.push({ posto: tf.posto, testo: `${t('obsidian.ricollocare.origin_heading',
                { titolo: tf.nudo, dove: tf.dovEra })}\n\n${senzaRigheVuoteInFondo(sotto.replace(/^\s*\n/, ''))}` });
            conti.testiSottoRicollocati++;
            conti.titoliTolti++;
            continue;
        }
        // La raccolta e le etichette (come prima): identiche a come le scrive
        // Kolibre e senza niente sotto si tolgono; altrimenti vanno in «da
        // ricollocare» col testo che avevano sotto.
        const identica = !tf.testo.includes('[[') && (tf.livello === 1 ? raccolte.has(tf.testo)
                                                                       : tf.livello === 2);
        if (sotto.trim() === '' && identica) {
            conti.titoliTolti++;
            continue;
        }
        const chiave = perTitolo.has(tf.nudo) ? 'obsidian.ricollocare.origin_duplicate_heading'
                                              : 'obsidian.ricollocare.origin_heading';
        daRicollocare.push({ posto: tf.posto, testo: `${t(chiave, { titolo: tf.nudo, dove: tf.dovEra })}\n\n${tf.intero}` });
        conti.titoliRicollocati++;
    }

    const parti = [testa];
    for (const sez of sezioni) {
        const tf = sez.dalFile;
        if (tf) {
            // Una voce dell'indice: il titolo com'e' nell'indice (Q24), al suo
            // livello. La raccolta e le etichette: il testo del file. Sotto,
            // byte per byte, quello che aveva sotto.
            const a = tf.intero.indexOf('\n');
            const voce = sez.chiave.startsWith('v');
            const testo = voce ? sez.titolo : tf.testo;
            parti.push(`${cancelletti(sez.livello)} ${testo}${a === -1 ? '' : tf.intero.slice(a)}`);
            if (tf.livello !== sez.livello) conti.titoliDiAltroLivello++;
            if (voce && tf.testo !== sez.titolo) conti.titoliRiscritti++;
        } else {
            parti.push(`${cancelletti(sez.livello)} ${sez.titolo}`);
            conti.titoliNuovi++;
        }
        // In ordine di pagina; a pari pagina (o senza) resta l'ordine del
        // file, poi le nuove (sezioniDelLibro ordina gia' cosi').
        for (const hl of sez.note) parti.push(blocchiDi.get(nomeDurevole(hl)));
    }
    if (sezioneR || daRicollocare.length) {
        parti.push(sezioneR || `# ${t('obsidian.ricollocare.title')}`);
        parti.push(...daRicollocare.sort((a, b) => a.posto - b.posto).map(r => r.testo));
    }
    conti.ricollocati = daRicollocare.length;
    const md = testoFm + parti.filter(x => x.trim() !== '').join('\n\n') + '\n';
    return { contenuto: conLeChiaviDelLibro(md, bookData), conti };
}

// ── Di chi e' un file ─────────────────────────────────────────────────────
//
// **Perche' serve.** Il file di un libro si chiama col template del nome
// (`{{title}}` di solito), e il nome non dice a quale libro appartiene. Un
// libro eliminato da Kolibre lascia il suo file nel vault (regola: il plugin
// non lo tocca mai); se poi arriva un libro vivo con lo STESSO titolo, il
// plugin trovava quel file e ci scriveva dentro le note dell'altro libro —
// aggiungendo blocchi, o riscrivendolo da zero col rifacimento e con
// «Reimporta tutto». Scrivere in un file le note di un altro libro equivale
// a rovinarlo.
//
// **Come si riconosce.** In ordine di certezza:
//   1. la chiave `kolibre_libro: "<biblioteca>/<id del libro>"` nel
//      frontmatter, che il plugin scrive dalla 1.7.1 in ogni file che crea;
//   2. il link di ogni blocco (`…/<biblioteca>/<id del libro>/n/<id nota>`,
//      vedi `_link_della_nota` in `backend/app/api/annotations.py`);
//   3. per un blocco senza link, il marcatore confrontato con le note di
//      questo libro.
// Un file senza chiave e senza blocchi non e' di nessuno, e si tratta come
// prima (ci si scrive).

const CHIAVE_DEL_LIBRO = 'kolibre_libro';
// L'autore del libro, accanto alla chiave: serve alla regola dei nomi
// (fileDelLibro) per sapere se il libro che occupa «Titolo» ha lo stesso
// autore anche quando quel libro non c'e' piu' nell'esportazione.
const CHIAVE_DELL_AUTORE = 'kolibre_autore';

// Il frontmatter in testa al file: `---`, righe, `---`. Il gruppo delle
// righe e' facoltativo per leggere anche un frontmatter vuoto.
const FRONTMATTER = /^---\r?\n(?:([\s\S]*?)\r?\n)?---[ \t]*(?:\r?\n|$)/;
function rigaDellaChiave(nome) {
    return new RegExp(`^${nome}[ \\t]*:[ \\t]*(.*?)[ \\t]*$`, 'm');
}

// Il link di un blocco: la biblioteca (in forma percentuale) e l'id del libro.
const LINK_DEL_BLOCCO = /\[🔗 Kolibre\]\(([^)\s]*?)\/([^/()\s]+)\/(\d+)\/n\/\d+\)/;

/** Il valore della chiave per questo libro, o null se mancano i dati. */
function valoreDellaChiave(bookData) {
    if (!bookData || bookData.book_id == null) return null;
    return `${bookData.library || ''}/${bookData.book_id}`;
}

/** Il valore della chiave del libro scritto nel frontmatter, o null. */
function chiaveNelFile(contenuto) {
    return valoreNelFrontmatter(contenuto, CHIAVE_DEL_LIBRO);
}

/** L'autore scritto nel frontmatter (`kolibre_autore`), o null. */
function autoreNelFile(contenuto) {
    return valoreNelFrontmatter(contenuto, CHIAVE_DELL_AUTORE);
}

/** Il valore di una chiave del frontmatter, o null. */
function valoreNelFrontmatter(contenuto, nome) {
    const fm = contenuto.match(FRONTMATTER);
    if (!fm || !fm[1]) return null;
    const riga = fm[1].match(rigaDellaChiave(nome));
    if (!riga) return null;
    const grezzo = riga[1];
    if (grezzo.startsWith('"')) {
        try { return String(JSON.parse(grezzo)); } catch (_) { return grezzo.slice(1, -1); }
    }
    if (grezzo.startsWith("'") && grezzo.endsWith("'") && grezzo.length >= 2) {
        return grezzo.slice(1, -1).replace(/''/g, "'");
    }
    return grezzo;
}

/**
 * Il contenuto con la chiave del libro nel frontmatter.
 *
 * Se il file (o il template dell'intestazione) ha gia' un frontmatter, la
 * chiave si aggiunge in fondo alle sue righe — o si sostituisce, se c'e'
 * gia' — senza toccare le altre. Se non ce l'ha, se ne mette uno in testa
 * con la sola chiave. Il resto del file resta com'e', byte per byte.
 */
function conUnaChiave(contenuto, nome, valore) {
    const riga = `${nome}: ${JSON.stringify(valore)}`;
    const cerca = rigaDellaChiave(nome);
    const fm = contenuto.match(FRONTMATTER);
    if (!fm) return `---\n${riga}\n---\n${contenuto}`;
    const righe = fm[1];
    const a_capo = fm[0].includes('\r\n') ? '\r\n' : '\n';
    let nuove;
    if (righe != null && cerca.test(righe)) nuove = righe.replace(cerca, riga);
    else nuove = righe ? `${righe}${a_capo}${riga}` : riga;
    const chiusura = fm[0].slice(fm[0].lastIndexOf('---'));
    return `---${a_capo}${nuove}${a_capo}${chiusura}${contenuto.slice(fm[0].length)}`;
}

/** Le chiavi di questo libro (libro e, se c'e', autore) nel frontmatter. */
function conLeChiaviDelLibro(contenuto, bookData) {
    const chiave = valoreDellaChiave(bookData);
    if (chiave === null) return contenuto;
    let fuori = conUnaChiave(contenuto, CHIAVE_DEL_LIBRO, chiave);
    if (bookData.author) fuori = conUnaChiave(fuori, CHIAVE_DELL_AUTORE, bookData.author);
    return fuori;
}

/** Per confrontare due autori: maiuscole e spazi non contano. */
function stessoAutore(a, b) {
    const norma = (x) => String(x || '').replace(/\s+/g, ' ').trim().toLowerCase();
    return norma(a) !== '' && norma(a) === norma(b);
}

/**
 * L'autore del libro che occupa un file: dal frontmatter, o — se il file ha
 * la chiave di un libro ancora vivo — da quello che dice l'esportazione.
 * `null` se non si sa (un file di un plugin vecchio, senza chiave).
 */
function autoreDelFile(contenuto, autori) {
    const scritto = autoreNelFile(contenuto);
    if (scritto !== null) return scritto;
    const chiave = chiaveNelFile(contenuto);
    if (chiave !== null && autori && autori.has(chiave)) return autori.get(chiave);
    return null;
}

/**
 * Di chi e' un file, rispetto a questo libro.
 *
 * Torna `{ di: 'questo' | 'altro' | 'nessuno', certo }`:
 *   - `questo`: la chiave e' la sua, oppure almeno un blocco e' suo.
 *     `certo` se lo dice la chiave o se TUTTI i blocchi sono suoi: e' la
 *     condizione per aggiungere la chiave a un file che non ce l'ha;
 *   - `altro`: la chiave e' di un altro libro, oppure ci sono blocchi di
 *     Kolibre e nessuno risulta di questo libro;
 *   - `nessuno`: niente chiave e niente blocchi.
 *
 * Un blocco col link si giudica dal link (biblioteca e id del libro), che
 * e' il dato certo. Uno senza link (scritto da un server che il link non lo
 * mandava) dal marcatore: il nome durevole, o il numero per il formato
 * vecchio, confrontato con le note che il server da' per questo libro.
 */
function diChiEIlFile(contenuto, bookData) {
    const mia = valoreDellaChiave(bookData);
    const scritta = chiaveNelFile(contenuto);
    if (scritta !== null) {
        return scritta === mia ? { di: 'questo', certo: true } : { di: 'altro', certo: true };
    }

    const nomi = new Set();
    const numeri = new Set();
    for (const hl of (bookData.highlights || [])) {
        nomi.add(nomeDurevole(hl));
        numeri.add(String(hl.id));
    }
    let miei = 0;
    let altrui = 0;
    const re = new RegExp(`${MARCATORE.source}|${MARCATORE_VECCHIO.source}`, 'g');
    let m;
    while ((m = re.exec(contenuto)) !== null) {
        const taglio = contenuto.lastIndexOf('\n***', m.index);
        const pezzo = contenuto.slice(taglio === -1 ? 0 : taglio, m.index);
        const link = pezzo.match(LINK_DEL_BLOCCO);
        let suo;
        if (link) {
            let biblioteca = link[2];
            try { biblioteca = decodeURIComponent(biblioteca); } catch (_) { /* resta com'e' */ }
            suo = bookData.book_id != null
                && biblioteca === (bookData.library || '')
                && link[3] === String(bookData.book_id);
        } else if (m[1] !== undefined) {
            suo = nomi.has(m[1]);
        } else {
            suo = numeri.has(m[3]);
        }
        if (suo) miei++; else altrui++;
    }
    if (miei) return { di: 'questo', certo: altrui === 0 };
    if (altrui) return { di: 'altro', certo: false };
    return { di: 'nessuno', certo: false };
}

// ── Il protocollo v1 (1.8.0) ──────────────────────────────────────────────
//
// **Da zero.** Fino alla 1.7.2 il plugin parlava con le rotte vecchie del
// server (`/token`, `/api/users/me/tokens`, `/api/kolibre/annotations/export`,
// `/api/kolibre/appunti/inventario`, `/api/tools/plugins/obsidian/...`), che
// hanno chiavi italiane. Dalla 1.8.0 parla con quelle di `/api/v1`, che
// dicono le stesse cose con chiavi inglesi. Il server tiene montate le
// vecchie per chi non ha ancora aggiornato.
//
// **Tutto il resto del plugin non cambia**: le funzioni qui sotto rimettono
// le risposte di v1 nella forma che il plugin leggeva gia' (`libri`/`indice`,
// `note` con `voce` e `id_durevole`, `istruzioni` con `non_mandare`,
// `rifai`, `conflitti`, `non_rimettere`, `ricrea`), e il racconto del plugin
// nella forma di v1. Cosi' la traduzione sta in un posto solo, e le prove
// che costruiscono un'esportazione o delle istruzioni a mano restano vere.

/** L'esportazione di `GET /api/v1/highlights/export` nella forma di prima:
 *  `{libri: {id: {indice: [{ordine, titolo, livello}]}}, note: [...]}`. */
function daEsportazioneV1(dati) {
    const libri = {};
    for (const [id, libro] of Object.entries((dati && dati.books) || {})) {
        libri[id] = {
            indice: ((libro && libro.toc) || []).map(v => ({ ordine: v.order, titolo: v.title, livello: v.level })),
        };
    }
    const note = ((dati && dati.highlights) || []).map(n => ({
        id: n.id,
        id_durevole: n.durable_id,
        book_id: n.book_id,
        library: n.library_slug,
        book_title: n.book_title,
        book_author: n.book_author,
        chapter: n.chapter,
        voce: n.toc_order,
        page: n.page,
        text: n.text,
        note: n.note,
        color: n.color,
        created_at: n.created_at,
        source: n.source,
        device_name: n.device_name,
        link: n.link,
    }));
    return { libri, note };
}

/** Il racconto del plugin (`file`, e le dichiarazioni `rifatti` e
 *  `conflitti_risolti`) nel corpo di `POST /api/v1/vault-notes/inventory`. */
function aRaccontoV1(file, dichiarazioni) {
    const d = dichiarazioni || {};
    return {
        files: (file || []).map(f => ({
            path: f.percorso,
            blocks: (f.blocchi || []).map(b => {
                const blocco = { durable_id: b.id_durevole, base_hash: b.impronta_base,
                                 current_hash: b.impronta_attuale };
                if (b.testo_attuale !== undefined) blocco.current_text = b.testo_attuale;
                return blocco;
            }),
        })),
        rebuilt: (d.rifatti || []).map(r => ({ book_id: r.book_id })),
        resolved_conflicts: d.conflitti_risolti || [],
    };
}

/** Le scelte di un conflitto: in v1 `server` e `vault`, nel plugin
 *  `kolibre` (vince il testo di Kolibre) e `mio` (resta quello del vault). */
const SCELTA_DA_V1 = { server: 'kolibre', vault: 'mio' };

/** La risposta al racconto, nella forma di prima: `{istruzioni: {...}}`. */
function daRispostaAlRaccontoV1(dati) {
    const i = (dati && dati.instructions) || {};
    const libro = x => ({ library: x.library_slug, book_id: x.book_id, titolo: x.title });
    return {
        istruzioni: {
            non_mandare: (i.do_not_send || []).map(libro),
            rifai: (i.rebuild || []).map(libro),
            conflitti: (i.conflicts || []).map(x => ({ id_durevole: x.durable_id,
                                                      scelta: SCELTA_DA_V1[x.choice] || x.choice })),
            non_rimettere: i.do_not_restore || [],
            ricrea: (i.recreate || []).map(x => ({ numero: x.number, book_id: x.book_id,
                                                  chiesta_il: x.requested_at })),
        },
    };
}

/** Il messaggio di un errore di v1 (`{"error": {"code", "message"}}`), o ''. */
function messaggioDErrore(resp) {
    try {
        const errore = resp && resp.json && resp.json.error;
        return (errore && typeof errore.message === 'string') ? errore.message : '';
    } catch (_) {
        // `resp.json` di Obsidian e' un getter che lancia se il corpo non e' JSON.
        return '';
    }
}

// ── Folder suggestion ─────────────────────────────────────────────────────

class FolderSuggest extends obsidian.AbstractInputSuggest {
    constructor(app, inputEl, onSelect) {
        super(app, inputEl);
        // Hooking selection via the documented onSelect() registration
        // instead of overriding selectSuggestion() directly: AbstractInputSuggest
        // has its OWN internal selectSuggestion implementation (added in the
        // Obsidian API well after this pattern was common in older plugin
        // examples) that setValue()s the input and closes the popup itself —
        // overriding it here silently shadowed that internal wiring, so a
        // click/Enter on a suggestion never actually landed (reported
        // directly: "mostra i suggerimenti ma non mi fa confermare").
        if (onSelect) {
            this.onSelect((folder) => {
                this.setValue(folder);
                this.inputEl.dispatchEvent(new Event('input', { bubbles: true }));
                onSelect(folder);
                this.close();
            });
        }
    }

    getSuggestions(query) {
        const folders = [];
        const lowerQuery = query.toLowerCase();
        const collect = (folder) => {
            for (const child of (folder.children || [])) {
                if (child instanceof obsidian.TFolder) {
                    if (child.path.toLowerCase().includes(lowerQuery)) {
                        folders.push(child.path);
                    }
                    collect(child);
                }
            }
        };
        collect(this.app.vault.getRoot());
        return folders.slice(0, 20);
    }

    renderSuggestion(folder, el) {
        el.createEl('span', { text: folder });
    }
}

// ── Import summary modal ──────────────────────────────────────────────────

class ImportSummaryModal extends obsidian.Modal {
    constructor(app, results) {
        super(app);
        this.results = results;
    }
    onOpen() {
        const { contentEl } = this;
        const { newFiles, updatedFiles, totalAdded } = this.results;
        const rebuiltFiles = this.results.rebuiltFiles || [];
        const renewed = this.results.renewed || 0;
        const carried = this.results.carried || 0;
        const resolved = this.results.resolved || 0;
        const blocked = this.results.blocked || 0;
        const left = this.results.left || 0;
        contentEl.createEl('h2', { text: t('obsidian.import_summary.title') });
        contentEl.createEl('p', { text: t('obsidian.import_summary.total', { count: totalAdded }) });
        if (newFiles.length > 0) {
            contentEl.createEl('h3', { text: t('obsidian.import_summary.new_files_heading', { count: newFiles.length }) });
            const ul = contentEl.createEl('ul');
            for (const f of newFiles) ul.createEl('li', { text: t('obsidian.import_summary.file_line', { title: f.title, count: f.count }) });
        }
        if (updatedFiles.length > 0) {
            contentEl.createEl('h3', { text: t('obsidian.import_summary.updated_files_heading', { count: updatedFiles.length }) });
            const ul = contentEl.createEl('ul');
            for (const f of updatedFiles) ul.createEl('li', { text: t('obsidian.import_summary.file_line_added', { title: f.title, count: f.count }) });
        }
        // I file rifatti stanno in una sezione loro: non sono «+N note», e
        // per ognuno si dice che cosa e' stato rigenerato, lasciato com'era
        // e spostato in «Scritto a mano, da ricollocare» (vedi rifaiIlFile).
        if (rebuiltFiles.length > 0) {
            contentEl.createEl('h3', { text: t('obsidian.import_summary.rebuilt_files_heading', { count: rebuiltFiles.length }) });
            const ul = contentEl.createEl('ul');
            for (const f of rebuiltFiles) {
                const li = ul.createEl('li', { text: t('obsidian.import_summary.file_line', { title: f.title, count: f.count }) });
                if (f.rigenerati !== undefined) {
                    const dettagli = [t('obsidian.import_summary.rebuilt_detail', {
                        rigenerati: f.rigenerati, lasciati: f.lasciati, nuovi: f.nuovi, ricollocati: f.ricollocati,
                    })];
                    if (f.intestazioneLasciata) dettagli.push(t('obsidian.import_summary.header_left'));
                    li.createEl('div', { text: dettagli.join(' · ') });
                }
            }
        }
        if (newFiles.length === 0 && updatedFiles.length === 0 && rebuiltFiles.length === 0) {
            contentEl.createEl('p', { text: t('obsidian.import_summary.no_changes') });
        }
        // Le righe che spiegano il lavoro che non si vede nei conti dei
        // file: i conflitti eseguiti, i marcatori rinnovati, i libri che si
        // e' lasciati stare perche' bloccati dalla pagina.
        for (const [quanti, chiave] of [
            [carried, 'obsidian.import_summary.carried'],
            [resolved, 'obsidian.import_summary.resolved'],
            [renewed, 'obsidian.import_summary.renewed'],
            [blocked, 'obsidian.import_summary.blocked'],
            [left, 'obsidian.import_summary.left'],
        ]) {
            if (quanti > 0) contentEl.createEl('p', { text: t(chiave, { count: quanti }) });
        }
        const closeBtn = contentEl.createEl('button', { text: t('obsidian.common.close'), cls: 'mod-cta' });
        closeBtn.style.marginTop = '16px';
        closeBtn.onclick = () => this.close();
    }
    onClose() {
        this.contentEl.empty();
    }
}

// ── Confirm modal ─────────────────────────────────────────────────────────

/**
 * Generic yes/no confirmation — used before the destructive full-reimport
 * command (see reimportAllHighlights). onConfirm only ever fires from the
 * "confirm" button; closing the modal any other way (Annulla, Esc, click
 * outside) never calls it.
 */
class ConfirmModal extends obsidian.Modal {
    constructor(app, { title, message, confirmText, onConfirm }) {
        super(app);
        this.title = title;
        this.message = message;
        this.confirmText = confirmText;
        this.onConfirm = onConfirm;
    }
    onOpen() {
        const { contentEl } = this;
        contentEl.createEl('h2', { text: this.title });
        contentEl.createEl('p', { text: this.message });
        const row = contentEl.createEl('div');
        row.style.display = 'flex';
        row.style.justifyContent = 'flex-end';
        row.style.gap = '8px';
        row.style.marginTop = '16px';
        const cancelBtn = row.createEl('button', { text: t('obsidian.common.cancel') });
        cancelBtn.onclick = () => this.close();
        const confirmBtn = row.createEl('button', { text: this.confirmText, cls: 'mod-warning' });
        confirmBtn.onclick = () => {
            this.close();
            this.onConfirm();
        };
    }
    onClose() {
        this.contentEl.empty();
    }
}

// ── Settings tab ──────────────────────────────────────────────────────────

class KolibreSettingTab extends obsidian.PluginSettingTab {
    constructor(app, plugin) {
        super(app, plugin);
        this.plugin = plugin;
    }

    display() {
        const { containerEl } = this;
        containerEl.empty();
        containerEl.createEl('h2', { text: 'Kolibre Highlights' });

        containerEl.createEl('h3', { text: t('obsidian.settings.section_login') });

        new obsidian.Setting(containerEl)
            .setName(t('obsidian.settings.server_url_name'))
            .setDesc(t('obsidian.settings.server_url_desc'))
            .addText(text => text
                .setPlaceholder('http://192.168.1.100:8081')
                .setValue(this.plugin.settings.serverUrl)
                .onChange(async v => {
                    this.plugin.settings.serverUrl = v.trim().replace(/\/$/, '');
                    await this.plugin.saveSettings();
                }));

        // Lo stato del collegamento (1.9.0, Q90): niente piu' nome e password.
        // Il plugin si collega con lo zip del sito, con un codice
        // d'accoppiamento o con un token fatto a mano.
        const statoSetting = new obsidian.Setting(containerEl)
            .setName(t('obsidian.settings.connection_name'))
            .setDesc(this.plugin.settings.authToken
                ? t('obsidian.settings.connected_as', { username: this.plugin.settings.username || '?' })
                : t('obsidian.settings.not_connected'));

        // L'accesso col codice d'accoppiamento (1.8.0): l'altra strada,
        // senza password. Il codice, come la password, vive solo in questa
        // casella e non si salva.
        const pairingSetting = new obsidian.Setting(containerEl)
            .setName(t('obsidian.settings.pairing_name'))
            .setDesc(t('obsidian.settings.pairing_desc'))
            .addText(text => {
                text.setPlaceholder('ABCDE-FGHJK');
                text.onChange(v => { this._codiceInCorso = v; });
            });
        pairingSetting.addButton(btn => {
            btn.setButtonText(t('obsidian.settings.pairing_button'));
            btn.onClick(async () => {
                btn.setDisabled(true);
                try {
                    const esito = await this.plugin.accoppiaConCodice(this._codiceInCorso || '');
                    this._codiceInCorso = '';
                    pairingSetting.descEl.style.color = 'var(--color-green)';
                    pairingSetting.setDesc(t('obsidian.settings.pairing_success', { username: esito.username }));
                    statoSetting.setDesc(t('obsidian.settings.connected_as', { username: esito.username }));
                } catch (err) {
                    pairingSetting.descEl.style.color = 'var(--color-red)';
                    pairingSetting.setDesc('✗ ' + err.message);
                } finally {
                    btn.setDisabled(false);
                }
            });
        });

        // Il token fatto a mano, dalla pagina dei token del sito (1.9.0):
        // come il codice, vive solo in questa casella finche' non lo si usa.
        const tokenSetting = new obsidian.Setting(containerEl)
            .setName(t('obsidian.settings.token_name'))
            .setDesc(t('obsidian.settings.token_desc'))
            .addText(text => {
                text.inputEl.type = 'password';
                text.setPlaceholder('kolibre_app_…');
                text.onChange(v => { this._tokenInCorso = v; });
            });
        tokenSetting.addButton(btn => {
            btn.setButtonText(t('obsidian.settings.token_button'));
            btn.onClick(async () => {
                btn.setDisabled(true);
                try {
                    const esito = await this.plugin.usaUnToken(this._tokenInCorso || '');
                    this._tokenInCorso = '';
                    tokenSetting.descEl.style.color = 'var(--color-green)';
                    tokenSetting.setDesc(t('obsidian.settings.token_success', { username: esito.username }));
                    statoSetting.setDesc(t('obsidian.settings.connected_as', { username: esito.username }));
                } catch (err) {
                    tokenSetting.descEl.style.color = 'var(--color-red)';
                    tokenSetting.setDesc('✗ ' + err.message);
                } finally {
                    btn.setDisabled(false);
                }
            });
        });

        containerEl.createEl('h3', { text: t('obsidian.settings.section_output') });

        new obsidian.Setting(containerEl)
            .setName(t('obsidian.settings.output_folder_name'))
            .setDesc(t('obsidian.settings.output_folder_desc'))
            .addText(text => {
                text.setPlaceholder('Libri')
                    .setValue(this.plugin.settings.outputFolder)
                    .onChange(async v => {
                        this.plugin.settings.outputFolder = v.trim().replace(/^\/|\/$/g, '');
                        await this.plugin.saveSettings();
                    });
                new FolderSuggest(this.app, text.inputEl, async (folder) => {
                    this.plugin.settings.outputFolder = folder.replace(/^\/|\/$/g, '');
                    text.setValue(folder);
                    await this.plugin.saveSettings();
                });
            });

        new obsidian.Setting(containerEl)
            .setName(t('obsidian.settings.filename_template_name'))
            .setDesc(t('obsidian.settings.filename_template_desc'))
            .addText(text => text
                .setPlaceholder('{{title}}')
                .setValue(this.plugin.settings.filenameTemplate)
                .onChange(async v => {
                    this.plugin.settings.filenameTemplate = v.trim() || '{{title}}';
                    await this.plugin.saveSettings();
                }));

        containerEl.createEl('h3', { text: t('obsidian.settings.section_header_template') });
        const headerDesc = containerEl.createEl('p', { cls: 'setting-item-description' });
        headerDesc.innerHTML = t('obsidian.settings.header_template_desc');

        const headerSetting = new obsidian.Setting(containerEl).setName(t('obsidian.settings.header_template_name'));
        headerSetting.addTextArea(ta => {
            ta.setPlaceholder(DEFAULT_BOOK_HEADER);
            ta.setValue(this.plugin.settings.bookHeaderTemplate ?? DEFAULT_BOOK_HEADER);
            ta.inputEl.rows = 5;
            ta.inputEl.style.fontFamily = 'var(--font-monospace, monospace)';
            ta.inputEl.style.width = '100%';
            ta.onChange(async v => {
                this.plugin.settings.bookHeaderTemplate = v;
                await this.plugin.saveSettings();
            });
        });

        containerEl.createEl('h3', { text: t('obsidian.settings.section_updates') });

        const aggiornamento = new obsidian.Setting(containerEl)
            .setName(t('obsidian.settings.plugin_version_name'))
            .setDesc(t('obsidian.settings.plugin_version_desc', { version: this.plugin.manifest.version }));

        aggiornamento.addButton(btn => {
            btn.setButtonText(t('obsidian.settings.check_update_button'));
            btn.onClick(async () => {
                btn.setDisabled(true);
                btn.setButtonText(t('obsidian.settings.checking_updates'));
                try {
                    const disponibile = await this.plugin.versioneSulServer();
                    if (!this.plugin._versioneMaggiore(disponibile, this.plugin.manifest.version)) {
                        aggiornamento.descEl.style.color = '';
                        aggiornamento.setDesc(t('obsidian.settings.already_latest', { version: this.plugin.manifest.version }));
                        return;
                    }
                    aggiornamento.setDesc(t('obsidian.settings.update_found_installing', { version: disponibile }));
                    // Da qui in poi gira il codice nuovo: questa scheda
                    // viene distrutta insieme al plugin vecchio, e non c'e'
                    // niente di utile da scrivere dopo.
                    await this.plugin.controllaAggiornamenti();
                } catch (err) {
                    aggiornamento.descEl.style.color = 'var(--color-red)';
                    aggiornamento.setDesc('✗ ' + err.message);
                } finally {
                    btn.setDisabled(false);
                    btn.setButtonText(t('obsidian.settings.check_update_button'));
                }
            });
        });
    }
}

// ── Main plugin ───────────────────────────────────────────────────────────

class KolibreHighlightsPlugin extends obsidian.Plugin {

    async onload() {
        await this.loadSettings();
        this.addSettingTab(new KolibreSettingTab(this.app, this));
        this.addCommand({
            id: 'kolibre-import-highlights',
            name: t('obsidian.command.import'),
            callback: () => this.importHighlights(),
        });
        this.addCommand({
            id: 'kolibre-reimport-all',
            name: t('obsidian.command.reimport_all'),
            callback: () => this.reimportAllHighlights(),
        });
        this.addCommand({
            id: 'kolibre-update-plugin',
            name: t('obsidian.command.check_update'),
            callback: () => this.controllaAggiornamenti(),
        });
    }

    async loadSettings() {
        this.settings = Object.assign({}, DEFAULT_SETTINGS, await this.loadData());
        await this._tolgiLaPasswordDalVault();
        await this._scambiaLaSessioneRimasta();
    }

    /**
     * Togli la password dal vault, una volta sola, a chi ce l'ha ancora.
     *
     * **Perché non basta smettere di salvarla.** Chi usa il plugin da prima
     * del 05/11/2026 ce l'ha già scritta dentro `data.json`, e quel file sta
     * nel vault — che è la cartella che la gente sincronizza, a volte in un
     * repository git: il difetto non è l'atto di scrivere, è il segreto che
     * sta lì.
     *
     * Fino alla 1.8.0 la si usava un'ultima volta per ottenere un token
     * d'applicazione. Dalla 1.9.0 (Q90) il plugin non manda mai nome e
     * password: la password si cancella e basta. Se il plugin non ha un
     * token d'applicazione, l'avviso dice di collegarsi con un codice
     * d'accoppiamento.
     */
    async _tolgiLaPasswordDalVault() {
        if (!('password' in this.settings)) return;
        delete this.settings.password;
        await this.saveSettings();
        if (!String(this.settings.authToken || '').startsWith('kolibre_app_')) {
            new obsidian.Notice(t('obsidian.notice.password_tolta'), 10000);
        }
    }

    /**
     * Una sessione rimasta (1.9.0): un plugin di prima che si e' collegato
     * con nome e password e non ha mai scambiato la sessione (il server di
     * allora era piu' vecchio) ha in `authToken` un JWT di sette giorni. Se
     * vale ancora si scambia adesso con un token d'applicazione, senza
     * chiedere niente; se e' scaduto si lascia, e la prima richiesta
     * rispondera' 401 col messaggio che dice di collegarsi col codice.
     */
    async _scambiaLaSessioneRimasta() {
        const sessione = String(this.settings.authToken || '');
        if (!sessione || sessione.startsWith('kolibre_app_') || !this.settings.serverUrl) return;
        try {
            const token = await this.scambiaConTokenDApplicazione(sessione);
            if (token) {
                this.settings.authToken = token;
                await this.saveSettings();
            }
        } catch (_) {
            // Server spento o irraggiungibile: si riprova al prossimo avvio.
        }
    }

    async saveSettings() {
        await this.saveData(this.settings);
    }

    // ── HTTP helpers ────────────────────────────────────────────────────

    /**
     * Ogni richiesta del plugin passa di qui, e porta
     * `X-Kolibre-Plugin: obsidian/<versione>` (1.7.1). Il server la scrive
     * sul token d'applicazione con cui arriva, e la pagina Integrazioni di
     * Kolibre dice, token per token, se il plugin e' da aggiornare.
     *
     * La versione e' quella del manifest caricato, cioe' del codice che sta
     * girando adesso: dopo un aggiornamento scaricato ma non ancora
     * ricaricato si dichiara ancora quella vecchia, che e' la verita'.
     */
    richiesta(opts) {
        const versione = this.manifest && this.manifest.version;
        const intestazione = versione ? { 'X-Kolibre-Plugin': `obsidian/${versione}` } : {};
        return obsidian.requestUrl({ ...opts, headers: { ...intestazione, ...(opts.headers || {}) } });
    }

    /**
     * Il nome con cui il token compare nella pagina dei token del sito:
     * «Obsidian (nome del vault)», se il vault si sa (1.9.0). Un invito col
     * suo nome vince su questo (lo decide il server).
     */
    nomeDelToken() {
        const vault = this.app && this.app.vault && typeof this.app.vault.getName === 'function'
            ? String(this.app.vault.getName() || '').trim() : '';
        return vault ? t('obsidian.token.name_vault', { vault }) : t('obsidian.token.name');
    }

    /**
     * Il collegamento con un **token fatto a mano** (1.9.0, Q90), dalla
     * pagina dei token del sito: deve essere un token d'applicazione, e il
     * server deve riconoscerlo (`GET /api/v1/users/me`). Un token che non
     * va non tocca niente di quello che c'era. Torna `{ username }`.
     */
    async usaUnToken(token) {
        const pulito = String(token || '').trim();
        if (!this.settings.serverUrl) throw new Error(t('obsidian.error.not_configured'));
        if (!pulito.startsWith('kolibre_app_')) throw new Error(t('obsidian.error.token_not_app'));
        const url = `${this.settings.serverUrl}/api/v1/users/me`;
        let resp;
        try {
            resp = await this.richiesta({ url, headers: { 'Authorization': `Bearer ${pulito}` }, throw: false });
        } catch (err) {
            throw new Error(t('obsidian.error.unreachable', { url, message: err.message }));
        }
        if (resp.status === 401 || resp.status === 403) throw new Error(t('obsidian.error.token_not_valid'));
        if (resp.status !== 200 || !resp.json || !resp.json.username) {
            throw new Error(t('obsidian.error.fetch_failed', { status: resp.status }));
        }
        this.settings.authToken = pulito;
        this.settings.username = resp.json.username;
        await this.saveSettings();
        return { username: resp.json.username };
    }

    /**
     * Scambia una sessione appena aperta con un **token per
     * l'applicazione**: non scade, si revoca dal portale, e permette a
     * questo plugin di non conservare la password.
     *
     * Se il server è più vecchio e non conosce quell'indirizzo si tiene il
     * token di sessione: il plugin continua a funzionare per sette giorni e
     * poi chiederà di riaccedere — che è il comportamento di prima, non un
     * guasto. Meglio così che rifiutarsi di collegarsi a un server che non
     * ha ancora aggiornato.
     */
    async scambiaConTokenDApplicazione(sessione) {
        // v1 (1.8.0): `name` e `scopes` al posto di `nome`, e la risposta
        // e' 201. `full` e' l'unico ambito che c'e' oggi.
        const resp = await this.richiesta({
            url: `${this.settings.serverUrl}/api/v1/users/me/tokens`,
            method: 'POST',
            headers: { 'Authorization': `Bearer ${sessione}`, 'Content-Type': 'application/json' },
            body: JSON.stringify({ name: this.nomeDelToken(), scopes: ['full'] }),
            throw: false,
        });
        if ((resp.status === 201 || resp.status === 200) && resp.json && resp.json.token) return resp.json.token;
        return null;
    }

    /**
     * L'accesso col **codice d'accoppiamento** (1.8.0), l'altra strada
     * oltre a nome e password.
     *
     * **Da zero.** Nel sito di Kolibre, dove si e' gia' entrati, si crea un
     * codice di dieci caratteri che vale un quarto d'ora e una volta sola.
     * Lo si scrive qui, e il plugin lo scambia (`POST /api/v1/pairing/redeem`,
     * una rotta pubblica: chi la chiama non ha ancora niente da presentare)
     * con un **token d'applicazione suo**, lo stesso che darebbe l'accesso
     * con la password. Cosi' la password non passa mai per Obsidian.
     *
     * Il token si salva, e anche il nome dell'account che il server dice:
     * e' quello che si legge nella casella «Nome utente». Un codice che non
     * apre non tocca niente di quello che c'era: il token di prima resta.
     *
     * Torna `{ username, tokenName }`; un errore ha il messaggio da
     * mostrare (codice sconosciuto o scaduto, forma sbagliata, troppi
     * tentativi, server irraggiungibile).
     */
    async accoppiaConCodice(codice) {
        const pulito = String(codice || '').trim();
        if (!this.settings.serverUrl) throw new Error(t('obsidian.error.not_configured'));
        if (!pulito) throw new Error(t('obsidian.error.pairing_empty'));
        const url = `${this.settings.serverUrl}/api/v1/pairing/redeem`;
        let resp;
        try {
            resp = await this.richiesta({
                url, method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ code: pulito, name: this.nomeDelToken(), platform: 'obsidian' }),
                throw: false,
            });
        } catch (err) {
            throw new Error(t('obsidian.error.unreachable', { url, message: err.message }));
        }
        if (resp.status === 404) throw new Error(t('obsidian.error.pairing_not_found'));
        if (resp.status === 422) throw new Error(t('obsidian.error.pairing_invalid'));
        if (resp.status === 429) throw new Error(t('obsidian.error.pairing_rate_limited'));
        const dati = resp.status === 200 ? resp.json : null;
        if (!dati || typeof dati.token !== 'string' || !dati.token) {
            throw new Error(t('obsidian.error.pairing_failed', { status: resp.status, message: messaggioDErrore(resp) }));
        }
        this.settings.authToken = dati.token;
        if (dati.username) this.settings.username = dati.username;
        await this.saveSettings();
        return { username: dati.username, tokenName: dati.token_name };
    }

    /**
     * Ogni chiamata a Kolibre che ha bisogno del token.
     *
     * **Il riaccesso automatico non c'è più, e non serve.** Fino al
     * 05/11/2026 qui, su un 401, il plugin rifaceva l'accesso con la
     * password salvata: era il rimedio alla scadenza dei sette giorni del
     * token di sessione, e il motivo per cui la password stava nel vault.
     * Con un token d'applicazione non c'è scadenza da compensare, quindi
     * non c'è niente da conservare — e un 401 adesso vuol dire una cosa
     * sola e vera: **quel token è stato revocato**, e va rifatto l'accesso
     * a mano. Riprovare da sé mentirebbe.
     */
    async authenticatedRequest(opts) {
        return this.richiesta({
            ...opts,
            headers: { ...(opts.headers || {}), 'Authorization': `Bearer ${this.settings.authToken}` },
            throw: false,
        });
    }

    async fetchHighlights() {
        const resp = await this.authenticatedRequest({
            url: `${this.settings.serverUrl}/api/v1/highlights/export`,
        });
        if (resp.status === 401) {
            throw new Error(t('obsidian.error.session_expired'));
        }
        if (resp.status !== 200) {
            throw new Error(t('obsidian.error.fetch_failed', { status: resp.status }));
        }
        // Nella forma di prima (`libri`, `note`): vedi «Il protocollo v1».
        return daEsportazioneV1(resp.json);
    }

    // ── Vault helpers ─────────────────────────────────────────────────────

    async ensureFolder(folderPath) {
        if (!folderPath) return;
        const parts = folderPath.split('/');
        let current = '';
        for (const part of parts) {
            current = current ? `${current}/${part}` : part;
            if (!this.app.vault.getAbstractFileByPath(current)) {
                try { await this.app.vault.createFolder(current); } catch (_) { /* already exists */ }
            }
        }
    }

    // ── Aggiornamento del plugin dal server ──────────────────────────────
    //
    // Stessa idea del plugin KOReader: il server sa quale versione ha in
    // casa e sa servire i file uno per uno, quindi il plugin puo'
    // riscriversi da solo invece di farsi reinstallare a mano ogni volta.
    //
    // Tre cautele, tutte per lo stesso motivo — qui si sta sovrascrivendo
    // il codice che sta girando:
    //
    // 1. si scarica TUTTO prima di scrivere QUALSIASI cosa. Una connessione
    //    che cade a meta' lascerebbe altrimenti un plugin fatto di due
    //    versioni diverse, che e' peggio di uno vecchio;
    // 2. ogni file viene confrontato con l'impronta dichiarata dal server:
    //    un download troncato arriva lo stesso come HTTP 200, e un main.js
    //    tagliato a meta' e' un plugin che non si carica piu';
    // 3. `data.json` non e' nell'elenco del server (vedi il manifest lato
    //    backend): le impostazioni di questo vault, token compreso, non si
    //    toccano.

    /** Confronta "1.2.10" e "1.3.0" come numeri, non come testo. */
    _versioneMaggiore(candidata, corrente) {
        const pezzi = (v) => String(v || '0').split('.').map((n) => parseInt(n, 10) || 0);
        const a = pezzi(candidata);
        const b = pezzi(corrente);
        for (let i = 0; i < Math.max(a.length, b.length); i++) {
            const x = a[i] || 0;
            const y = b[i] || 0;
            if (x !== y) return x > y;
        }
        return false;
    }

    async _impronta(arrayBuffer) {
        const digest = await crypto.subtle.digest('SHA-256', arrayBuffer);
        return Array.from(new Uint8Array(digest)).map((b) => b.toString(16).padStart(2, '0')).join('');
    }

    /**
     * La versione DAVVERO installata, letta dal manifest.json sul disco.
     *
     * Non `this.manifest.version`: Obsidian tiene in memoria i manifest dei
     * plugin e li rilegge all'avvio, non quando un plugin viene spento e
     * riacceso. Dopo un auto-aggiornamento `this.manifest` resta quindi
     * quello VECCHIO — il plugin si ritrovava a credersi la versione di
     * prima, riproporre l'aggiornamento, riscaricarlo, ricaricarsi, e
     * ricominciare. Difetto riscontrato in uso: il plugin si credeva ancora
     * alla 1.0.4 e continuava ad aggiornarsi da solo.
     */
    async versioneInstallata() {
        try {
            const grezzo = await this.app.vault.adapter.read(`${this.manifest.dir}/manifest.json`);
            const v = JSON.parse(grezzo).version;
            if (v) return String(v);
        } catch (err) {
            // Manifest illeggibile: meglio quello in memoria di niente.
        }
        return this.manifest.version;
    }

    /** La versione sul server, o null se non si riesce a chiedere. */
    async versioneSulServer() {
        const url = `${this.settings.serverUrl}/api/v1/plugins/obsidian/version`;
        const resp = await this.richiesta({ url, throw: false });
        if (resp.status !== 200) throw new Error(t('obsidian.error.server_responded', { status: resp.status }));
        return resp.json && resp.json.version;
    }

    /**
     * Scarica e installa l'ultima versione. Torna la versione installata,
     * o null se non c'era niente da fare.
     */
    async aggiornaPlugin(forza = false) {
        if (!this.settings.serverUrl) throw new Error(t('obsidian.error.not_configured'));
        const base = `${this.settings.serverUrl}/api/v1/plugins/obsidian`;

        // `?language=` (`?lingua=` fino alla 1.7.2): i file che arrivano
        // devono essere nella stessa lingua di quelli installati, altrimenti
        // l'aggiornamento riporta il plugin in inglese.
        const manifest = await this.richiesta({ url: `${base}/manifest?language=${ACTIVE_LANG}`, throw: false });
        if (manifest.status !== 200) throw new Error(t('obsidian.error.server_responded', { status: manifest.status }));
        const { version, files, checksums } = manifest.json || {};
        if (!version || !Array.isArray(files) || files.length === 0) {
            throw new Error(t('obsidian.error.invalid_file_list'));
        }
        if (!forza && !this._versioneMaggiore(version, await this.versioneInstallata())) return null;

        const scaricati = [];
        for (const rel of files) {
            const resp = await this.richiesta({ url: `${base}/files/${rel}?language=${ACTIVE_LANG}`, throw: false });
            if (resp.status !== 200) throw new Error(t('obsidian.error.file_fetch_failed', { file: rel, status: resp.status }));
            const dati = resp.arrayBuffer;
            const atteso = (checksums || {})[rel];
            if (atteso) {
                // La lunghezza si controlla sempre, ed e' il controllo che
                // prende il caso reale: una connessione che cade a meta'
                // consegna comunque un HTTP 200 con un corpo corto.
                // `size_bytes` in v1 (`size` fino alla 1.7.2).
                if (dati.byteLength !== atteso.size_bytes) {
                    throw new Error(t('obsidian.error.incomplete_download', { file: rel, actual: dati.byteLength, expected: atteso.size_bytes }));
                }
                // L'impronta e' un controllo in piu', non l'unico: se
                // l'ambiente non offre crypto.subtle si rinuncia a questa
                // invece di rinunciare all'aggiornamento.
                if (crypto && crypto.subtle && await this._impronta(dati) !== atteso.sha256) {
                    throw new Error(t('obsidian.error.checksum_mismatch', { file: rel }));
                }
            }
            scaricati.push({ rel, dati });
        }

        // Solo adesso si scrive: da qui in poi non si torna indietro.
        const cartella = this.manifest.dir;
        for (const { rel, dati } of scaricati) {
            await this.app.vault.adapter.writeBinary(`${cartella}/${rel}`, dati);
        }
        return version;
    }

    /**
     * Il giro completo come lo vede l'utente: controlla, aggiorna, e
     * ricarica il plugin. Il ricaricamento e' l'ultima istruzione utile di
     * questa funzione: da li' in poi sta girando il codice NUOVO.
     */
    async controllaAggiornamenti(silenzioso = false) {
        try {
            const versione = await this.aggiornaPlugin();
            if (!versione) {
                if (!silenzioso) {
                    new obsidian.Notice(t('obsidian.notice.update_already_current', { version: await this.versioneInstallata() }));
                }
                return;
            }
            new obsidian.Notice(t('obsidian.notice.update_installed_reloading', { version: versione }), 6000);
            // Nota: dopo il ricaricamento `this.manifest` di Obsidian resta
            // la versione VECCHIA finche' non si riavvia Obsidian. E' per
            // questo che il confronto qui sopra legge il manifest dal disco:
            // altrimenti il plugin si riaggiornerebbe all'infinito.
            // Il ricaricamento ha un try/catch suo: i file NUOVI sono gia'
            // sul disco, quindi se fallisce l'aggiornamento e' comunque
            // riuscito e va detto cosi'. Metterlo insieme al resto farebbe
            // comparire "aggiornamento non riuscito" dopo un aggiornamento
            // perfettamente riuscito, e chi legge riproverebbe a vuoto.
            try {
                const id = this.manifest.id;
                await this.app.plugins.disablePlugin(id);
                await this.app.plugins.enablePlugin(id);
            } catch (err) {
                new obsidian.Notice(t('obsidian.notice.reload_failed', { version: versione }), 10000);
            }
        } catch (err) {
            if (!silenzioso) new obsidian.Notice(t('obsidian.notice.update_failed', { message: err.message }), 8000);
        }
    }

    // ── Core import logic ────────────────────────────────────────────────

    // ── Il racconto al server, e le istruzioni che torna ─────────────────


    /**
     * Il file in cui scrivere le note di un libro: mai quello di un altro.
     * **Una regola sola per i nomi** (1.7.1), nei tre percorsi
     * (importazione, rifacimento, «Reimporta tutto»).
     *
     * **Prima di tutto la stabilita'**: un libro che ha gia' il suo file lo
     * ritrova, prima di qualunque ricalcolo del nome — e il nome non si
     * ricalcola a ogni giro. Se poi l'altro libro sparisce, «Titolo
     * (Autore)» resta «Titolo (Autore)». Quindi, in ordine:
     *   1. il file che porta la chiave di questo libro, dovunque sia nella
     *      cartella (`indice`, letto una volta per comando);
     *   2. fra i nomi che la regola puo' dare — «Titolo», «Titolo
     *      (Autore)», «Titolo (2)», «Titolo (3)»… — il primo che e' gia' di
     *      questo libro; oppure «Titolo» se non e' di nessuno (niente
     *      chiave, niente blocchi), come si e' sempre fatto;
     *   3. un nome nuovo: «Titolo» se e' libero; altrimenti «Titolo
     *      (Autore)», se l'autore del libro che occupa «Titolo» e' diverso
     *      (o non si sa) e quel nome e' libero; altrimenti il primo
     *      «Titolo (n)» libero, da 2.
     *
     * **La guardia della riscrittura** (`riscrittura`: rifacimento e
     * «Reimporta tutto»): un file si rifa' (rifaiIlFile) solo se e'
     * SICURAMENTE di questo libro — la chiave, o tutti i blocchi suoi. Un
     * file misto (blocchi di questo libro e di altri) o di nessuno resta
     * byte per byte, e il libro va nel suo file distinto con la regola qui
     * sopra. L'importazione normale invece in un file misto aggiunge e
     * basta, come prima.
     *
     * Torna `{ filename, basename, existing, contenuto, appartenenza }`;
     * `existing` e' null se il file va creato.
     */
    async fileDelLibro(folder, basename, bookData, opzioni = {}) {
        const { riscrittura = false, indice = null, autori = null } = opzioni;
        const vault = this.app.vault;
        const mia = valoreDellaChiave(bookData);
        const voce = async (filename, nome) => {
            const existing = vault.getAbstractFileByPath(filename);
            if (!existing) return { filename, basename: nome, existing: null, contenuto: null, appartenenza: null };
            const contenuto = await vault.read(existing);
            return { filename, basename: nome, existing, contenuto, appartenenza: diChiEIlFile(contenuto, bookData) };
        };

        // 1. Il file con la chiave di questo libro, comunque si chiami.
        if (mia !== null && indice) {
            for (const percorso of [...(indice.get(mia) || [])].sort()) {
                const nome = percorso.slice(percorso.lastIndexOf('/') + 1).replace(/\.md$/, '');
                const v = await voce(percorso, nome);
                if (v.existing && v.appartenenza.di === 'questo' && v.appartenenza.certo) return v;
            }
        }

        // 2. I nomi della regola, in ordine. Il numero piu' alto che c'e'
        //    nella cartella dice fin dove guardare: un « (3)» di questo libro
        //    si ritrova anche se il « (2)» e' stato cancellato.
        const conAutore = bookData.author ? sanitizeFilename(`${basename} (${bookData.author})`) : null;
        const prefisso = `${folder}/${basename} (`;
        let ultimo = 1;
        for (const f of vault.getMarkdownFiles()) {
            if (!f.path.startsWith(prefisso)) continue;
            const m = f.path.slice(prefisso.length).match(/^(\d+)\)\.md$/);
            if (m) ultimo = Math.max(ultimo, Number(m[1]));
        }
        const candidati = [basename];
        if (conAutore && conAutore !== basename) candidati.push(conAutore);
        for (let n = 2; n <= ultimo; n++) candidati.push(`${basename} (${n})`);
        const viste = new Map();
        for (const nome of candidati) {
            const v = await voce(`${folder}/${nome}.md`, nome);
            viste.set(nome, v);
            if (!v.existing) continue;
            const a = v.appartenenza;
            if (a.di === 'questo' && (a.certo || !riscrittura)) return v;
            if (nome === basename && a.di === 'nessuno' && !riscrittura) return v;
        }

        // 3. Un nome nuovo.
        const base = viste.get(basename);
        if (!base.existing) return base;
        if (conAutore && conAutore !== basename) {
            const altro = autoreDelFile(base.contenuto, autori);
            const v = viste.get(conAutore);
            if (!stessoAutore(altro, bookData.author) && !v.existing) return v;
        }
        for (let n = 2; ; n++) {
            const nome = `${basename} (${n})`;
            const v = viste.get(nome) || await voce(`${folder}/${nome}.md`, nome);
            if (!v.existing) return v;
        }
    }

    /**
     * Le chiavi dei file della cartella: chiave del libro → percorsi. Si
     * legge una volta per comando, e serve a fileDelLibro per ritrovare il
     * file di un libro comunque si chiami.
     */
    async indiceDelleChiavi(folder) {
        const indice = new Map();
        for (const f of this.app.vault.getMarkdownFiles()) {
            if (!f.path.startsWith(`${folder}/`)) continue;
            const chiave = chiaveNelFile(await this.app.vault.read(f));
            if (chiave === null) continue;
            if (!indice.has(chiave)) indice.set(chiave, []);
            indice.get(chiave).push(f.path);
        }
        return indice;
    }

    /**
     * Legge i file della cartella delle note e compone il racconto.
     *
     * Si guardano **i file sul disco**, non un registro tenuto da parte: e'
     * tutto il senso della fotografia. Un file che hai cancellato non c'e',
     * e il server lo sapra'.
     */
    async raccogliLInventario() {
        const cartella = this.settings.outputFolder || 'Libri';
        const file = this.app.vault.getMarkdownFiles()
            .filter(f => f.path === cartella || f.path.startsWith(`${cartella}/`));
        const fuori = [];
        let muti = 0;
        for (const f of file) {
            const inv = inventarioDelFile(f.path, await this.app.vault.read(f));
            muti += inv.muti;
            if (inv.blocchi.length) fuori.push({ percorso: inv.percorso, blocchi: inv.blocchi });
        }
        return { file: fuori, muti };
    }

    /**
     * Racconta, e torna le istruzioni.
     *
     * **Un racconto che non va a buon fine non ferma l'importazione.** La
     * pagina restera' con la fotografia di prima, che e' un fastidio; non
     * importare le note per quel motivo sarebbe peggio. Si scrive in
     * console e si va avanti.
     */
    async mandaInventario(file, dichiarazioni) {
        // v1 (1.8.0): il racconto va con le chiavi inglesi, e la risposta
        // torna nella forma di prima (`istruzioni`): vedi «Il protocollo v1».
        const corpo = aRaccontoV1(file, dichiarazioni);
        try {
            const resp = await this.authenticatedRequest({
                url: `${this.settings.serverUrl}/api/v1/vault-notes/inventory`,
                method: 'POST',
                contentType: 'application/json',
                body: JSON.stringify(corpo),
            });
            if (resp.status !== 200) {
                // 404: un server piu' vecchio di questo plugin, che non ha
                // ancora la pagina degli appunti. Non e' un errore da
                // mostrare, e' una versione.
                if (resp.status !== 404) {
                    console.warn('[Kolibre] Il racconto non e\' stato accettato:', resp.status);
                }
                return null;
            }
            return daRispostaAlRaccontoV1(resp.json);
        } catch (err) {
            console.warn('[Kolibre] Il racconto non e\' partito:', err.message);
            return null;
        }
    }

    /**
     * Il comando «Importa evidenziazioni»: il giro intero.
     *
     * **Due racconti, non uno.** Il primo serve a prendere le istruzioni
     * (il server le manda nella risposta, perche' e' il momento in cui il
     * plugin sta per lavorare). Il secondo, solo se si e' scritto qualcosa,
     * serve a due cose: aggiornare la fotografia — altrimenti la pagina
     * resterebbe a com'era prima della scrittura — e **dichiarare le
     * istruzioni eseguite**, che e' quello che le spegne.
     */
    async importHighlights() {
        if (!this.settings.serverUrl || !this.settings.authToken) {
            new obsidian.Notice(t('obsidian.notice.not_configured'));
            return;
        }

        const notice = new obsidian.Notice(t('obsidian.notice.importing'), 0);
        try {
            const esportato = await this.fetchHighlights();
            const highlights = (esportato && esportato.note) || [];
            if (highlights.length === 0) {
                notice.hide();
                new obsidian.Notice(t('obsidian.notice.no_highlights_found'), 5000);
                return;
            }

            const books = groupHighlightsByBook(highlights, esportato.libri);
            const folder = this.settings.outputFolder || 'Libri';
            await this.ensureFolder(folder);
            const indice = await this.indiceDelleChiavi(folder);
            const autori = autoriDeiLibri(books);

            const primo = await this.raccogliLInventario();
            const risposta = await this.mandaInventario(primo.file);
            const istruzioni = (risposta && risposta.istruzioni) || {};
            // «Non mandarlo» parla di un libro: si riconosce dal suo id.
            const daNonMandare = new Set((istruzioni.non_mandare || [])
                .map(x => String(x.book_id)));
            // Il rifacimento parla di un libro: si riconosce dal suo id.
            const daRifare = new Map((istruzioni.rifai || [])
                .map(x => [String(x.book_id), x]));
            const scelte = new Map((istruzioni.conflitti || [])
                .map(x => [x.id_durevole, x.scelta]));
            const nonRimettere = new Set(istruzioni.non_rimettere || []);
            const notePerNome = new Map(highlights.map(hl => [nomeDurevole(hl), hl]));
            const ricrea = ricreazioniDaEseguire(istruzioni.ricrea, this.settings.ultimaRicreazione);
            let ricreati = 0;

            const newFiles = [];
            const updatedFiles = [];
            const rebuiltFiles = [];
            const rifatti = [];
            const conflittiRisolti = [];
            let totalAdded = 0;
            let totalRinnovati = 0;
            let totalRiportati = 0;
            let bloccati = 0;
            let lasciati = 0;

            for (const bookData of Object.values(books)) {
                const chiave = String(bookData.book_id);
                // «Non mandarlo» vuol dire smetti di aggiornarlo: il file
                // che c'e' resta dov'e', intoccato.
                if (daNonMandare.has(chiave)) { bloccati++; continue; }

                // «Ricrea da zero» (7.9): il file vecchio nel cestino del
                // vault, e uno nuovo con tutte le note del server. Chiude
                // anche un rifacimento chiesto dalla pagina, e i conflitti
                // di quelle note, come un file nuovo.
                if (ricrea.tutti || ricrea.libri.has(chiave)) {
                    await this._ricreaIlFile(folder, bookData, indice, autori);
                    ricreati++;
                    newFiles.push({ title: bookData.title, count: bookData.highlights.length });
                    totalAdded += bookData.highlights.length;
                    const rif = daRifare.get(chiave);
                    if (rif) rifatti.push({ book_id: rif.book_id });
                    for (const hl of bookData.highlights) {
                        const nome = nomeDurevole(hl);
                        if (scelte.has(nome)) conflittiRisolti.push(nome);
                    }
                    continue;
                }

                const template = this.settings.filenameTemplate || '{{title}}';
                // Mai il file di un altro libro: la regola dei nomi e la
                // guardia del rifacimento stanno in fileDelLibro.
                const rifacimento = daRifare.get(String(bookData.book_id));
                const scelto = await this.fileDelLibro(
                    folder, applyFilenameTemplate(template, bookData), bookData,
                    { riscrittura: !!rifacimento, indice, autori });
                const { filename, basename, existing } = scelto;
                // Il rifacimento chiesto dalla pagina mette nel file le note
                // del server, tutte (come prima del 03/12/2026); quello che
                // c'e' gia' nel file lo tratta rifaiIlFile, col principio.
                const daScrivere = rifacimento
                    ? bookData.highlights
                    : noteDaScrivere(bookData.highlights, nonRimettere);

                // **Un file che hai cancellato non si ricrea**, se non c'e'
                // niente di nuovo da metterci dentro.
                if (!existing && !rifacimento && daScrivere.length === 0) {
                    lasciati++;
                    continue;
                }

                if (existing && rifacimento) {
                    // Il rifacimento di un file che c'e': si rigenera solo
                    // quello che e' identico a cio' che Kolibre aveva scritto
                    // (rifaiIlFile). Le scelte sui conflitti si eseguono
                    // prima, come nell'importazione normale.
                    const esito = this._rifaiIlFileEsistente(
                        scelto.contenuto, { ...bookData, highlights: daScrivere }, basename, scelte, notePerNome);
                    await this.app.vault.modify(existing, esito.contenuto);
                    rebuiltFiles.push({ title: bookData.title, count: daScrivere.length, ...esito.conti });
                    totalRinnovati += esito.rinnovati;
                    conflittiRisolti.push(...esito.risolti);
                    rifatti.push({ book_id: rifacimento.book_id });
                    continue;
                }

                if (!existing) {
                    const content = buildNewFile({ ...bookData, highlights: daScrivere },
                                                 this.settings, basename);
                    await this.app.vault.create(filename, content);
                    registraNellIndice(indice, bookData, filename);
                    newFiles.push({ title: bookData.title, count: daScrivere.length });
                    totalAdded += daScrivere.length;
                    if (rifacimento) {
                        // Il server riconosce il libro dal solo
                        // `book_id` (Kolibre 2.0, plugin 1.7.0).
                        rifatti.push({ book_id: rifacimento.book_id });
                        // Un file NUOVO porta il testo del server in ogni
                        // blocco: i conflitti di quelle note sono chiusi per
                        // costruzione, qualunque fosse la scelta.
                        for (const hl of bookData.highlights) {
                            const nome = nomeDurevole(hl);
                            if (scelte.has(nome)) conflittiRisolti.push(nome);
                        }
                    }
                    continue;
                }

                let contenuto = scelto.contenuto;
                let cambiato = false;

                // Un file che e' sicuramente di questo libro e non ha ancora
                // la chiave (scritto da un plugin piu' vecchio) la riceve: e'
                // quello che lo protegge al giro dopo, anche se un giorno
                // il libro sparisse e ne arrivasse un altro con lo stesso
                // titolo.
                const chiaveMia = valoreDellaChiave(bookData);
                if (scelto.appartenenza.di === 'questo' && scelto.appartenenza.certo
                        && chiaveMia !== null && chiaveNelFile(contenuto) === null) {
                    contenuto = conLeChiaviDelLibro(contenuto, bookData);
                    cambiato = true;
                }

                // «Vince il mio» appena eseguito: il riporto qui sotto NON deve
                // toccare quei blocchi. La base e' stata appena spostata sul
                // testo della persona, quindi il blocco sembrerebbe «non
                // toccato» col server diverso, e verrebbe riscritto col testo
                // del server nello stesso giro: la scelta si annullava da sola
                // (prove/vince_il_mio_resta.js).
                const appenaMiei = new Set();
                if (scelte.size) {
                    const esito = applicaLeScelte(contenuto, scelte, notePerNome);
                    if (esito.risolti.length) {
                        contenuto = esito.contenuto;
                        cambiato = true;
                        conflittiRisolti.push(...esito.risolti);
                        for (const nome of esito.risolti) if (scelte.get(nome) === 'mio') appenaMiei.add(nome);
                    }
                }

                // I brani cambiati solo in Kolibre si riportano senza che
                // nessuno debba decidere niente: e' il caso che si risolve
                // da se'.
                const riporto = riportaIBlocchiCambiati(contenuto, notePerNome, appenaMiei);
                if (riporto.riportati.length) {
                    contenuto = riporto.contenuto;
                    cambiato = true;
                    totalRiportati += riporto.riportati.length;
                }

                const { content, added, rinnovati } = mergeHighlights(
                    contenuto, { ...bookData, highlights: daScrivere });
                if (added > 0 || rinnovati > 0) { contenuto = content; cambiato = true; }
                if (cambiato) await this.app.vault.modify(existing, contenuto);
                if (added > 0) {
                    updatedFiles.push({ title: bookData.title, count: added });
                    totalAdded += added;
                }
                totalRinnovati += rinnovati || 0;
            }

            const haScritto = totalAdded > 0 || rebuiltFiles.length > 0
                || totalRinnovati > 0 || conflittiRisolti.length > 0
                || totalRiportati > 0 || ricreati > 0;
            if (haScritto || rifatti.length) {
                const secondo = await this.raccogliLInventario();
                await this.mandaInventario(secondo.file, {
                    rifatti,
                    conflitti_risolti: conflittiRisolti,
                });
            }
            // Solo arrivati qui, cioe' a lavoro finito: un'importazione
            // interrotta a meta' ripete la richiesta alla volta dopo.
            await this._ricordaLaRicreazione(ricrea);
            if (ricreati > 0) new obsidian.Notice(t('obsidian.notice.ricreati', { count: ricreati }), 10000);

            notice.hide();
            if (!haScritto) {
                new obsidian.Notice(t('obsidian.notice.nothing_new'), 5000);
            } else {
                new ImportSummaryModal(this.app, {
                    newFiles, updatedFiles, rebuiltFiles, totalAdded,
                    renewed: totalRinnovati, resolved: conflittiRisolti.length,
                    carried: totalRiportati, blocked: bloccati, left: lasciati,
                }).open();
            }
        } catch (err) {
            notice.hide();
            new obsidian.Notice(t('obsidian.notice.generic_error', { message: err.message }), 10000);
            console.error('[Kolibre] Import error:', err);
        }
    }

    /**
     * Entry point for the destructive command — only ever shows the
     * confirmation, never touches the vault itself. See ConfirmModal and
     * _runFullReimport (the part that actually writes files, only reached
     * from the modal's own confirm button).
     */
    /**
     * Ricrea da zero il file di un libro (7.9): il file che c'e', se e'
     * SICURAMENTE di questo libro (`fileDelLibro` con `riscrittura`), va nel
     * cestino del vault (`vault.trash(file, false)`, cioe' `.trash`), e al
     * suo posto nasce un file nuovo con tutte le note del server. Un file
     * misto o di un altro libro non si tocca: il libro va in un file suo.
     */
    async _ricreaIlFile(folder, bookData, indice, autori) {
        const template = this.settings.filenameTemplate || '{{title}}';
        const scelto = await this.fileDelLibro(
            folder, applyFilenameTemplate(template, bookData), bookData,
            { riscrittura: true, indice, autori });
        if (scelto.existing) await this.app.vault.trash(scelto.existing, false);
        await this.app.vault.create(scelto.filename, buildNewFile(bookData, this.settings, scelto.basename));
        registraNellIndice(indice, bookData, scelto.filename);
    }

    /** Ricorda l'ultima richiesta «ricrea» eseguita da questo vault. */
    async _ricordaLaRicreazione(ricrea) {
        if (ricrea.ultimo > (Number(this.settings.ultimaRicreazione) || 0)) {
            this.settings.ultimaRicreazione = ricrea.ultimo;
            await this.saveSettings();
        }
    }

    async reimportAllHighlights() {
        if (!this.settings.serverUrl || !this.settings.authToken) {
            new obsidian.Notice(t('obsidian.notice.not_configured'));
            return;
        }
        new ConfirmModal(this.app, {
            title: t('obsidian.reimport.title'),
            message: t('obsidian.reimport.message'),
            confirmText: t('obsidian.reimport.confirm_button'),
            onConfirm: () => this._runFullReimport(),
        }).open();
    }

    /**
     * Il rifacimento di un file che c'e' gia', per i due percorsi
     * (istruzione `rifai` della pagina e «Reimporta tutto»).
     *
     * Prima i marcatori del formato vecchio diventano nuovi (come
     * nell'importazione), poi si eseguono le scelte sui conflitti di questo
     * file, poi rifaiIlFile. Un «vince il mio» appena eseguito non si
     * rigenera: la sua base e' stata spostata sul testo del vault, e il
     * rifacimento lo annullerebbe col testo del server.
     *
     * Si dichiarano risolti solo i conflitti eseguiti davvero: un blocco in
     * conflitto senza scelta e' un blocco modificato, e resta com'e'.
     */
    _rifaiIlFileEsistente(contenuto, bookData, basename, scelte, notePerNome) {
        const notePerId = new Map((bookData.highlights || []).map(hl => [String(hl.id), hl]));
        const rinnovo = rinnovaIMarcatori(contenuto, notePerId);
        let fuori = rinnovo.contenuto;
        let risolti = [];
        const daLasciare = new Set();
        if (scelte && scelte.size) {
            const esito = applicaLeScelte(fuori, scelte, notePerNome);
            fuori = esito.contenuto;
            risolti = esito.risolti;
            for (const nome of risolti) if (scelte.get(nome) === 'mio') daLasciare.add(nome);
        }
        const rifatto = rifaiIlFile(fuori, bookData, this.settings, basename, { daLasciare });
        return { contenuto: rifatto.contenuto, conti: rifatto.conti, risolti, rinnovati: rinnovo.rinnovati };
    }

    /**
     * «Reimporta tutto»: ogni libro dell'esportazione nel suo file. Un file
     * che c'e' gia' si rifa' col principio di rifaiIlFile (dal 03/12/2026:
     * prima si riscriveva da zero con buildNewFile, e quello che c'era
     * scritto a mano spariva); uno che non c'e' nasce con buildNewFile.
     */
    async _runFullReimport() {
        const notice = new obsidian.Notice(t('obsidian.notice.full_reimporting'), 0);
        try {
            const esportato = await this.fetchHighlights();
            const highlights = (esportato && esportato.note) || [];
            if (highlights.length === 0) {
                notice.hide();
                new obsidian.Notice(t('obsidian.notice.no_highlights_found'), 5000);
                return;
            }

            const books = groupHighlightsByBook(highlights, esportato.libri);
            const folder = this.settings.outputFolder || 'Libri';
            await this.ensureFolder(folder);
            const indice = await this.indiceDelleChiavi(folder);
            const autori = autoriDeiLibri(books);

            // **Anche qui i libri bloccati si lasciano stare.** «Non
            // mandarlo» e' una regola sui dati decisa dalla pagina, non una
            // preferenza di questo comando: un comando che la scavalca
            // riscriverebbe proprio il file che era stato messo al riparo.
            const risposta = await this.mandaInventario((await this.raccogliLInventario()).file);
            const istruzioni = (risposta && risposta.istruzioni) || {};
            // «Non mandarlo» parla di un libro: si riconosce dal suo id.
            const daNonMandare = new Set((istruzioni.non_mandare || [])
                .map(x => String(x.book_id)));

            const newFiles = [];
            const rebuiltFiles = [];
            const rifatti = [];
            const conflittiRisolti = [];
            let totalAdded = 0;
            let totalRinnovati = 0;
            let bloccati = 0;

            // Il rifacimento parla di un libro: si riconosce dal suo id.
            const daRifare = new Map((istruzioni.rifai || [])
                .map(x => [String(x.book_id), x]));
            const scelte = new Map((istruzioni.conflitti || [])
                .map(x => [x.id_durevole, x.scelta]));
            const notePerNome = new Map(highlights.map(hl => [nomeDurevole(hl), hl]));
            // «Ricrea da zero» (7.9) vale anche qui, come nell'importazione.
            const ricrea = ricreazioniDaEseguire(istruzioni.ricrea, this.settings.ultimaRicreazione);
            let ricreati = 0;

            for (const bookData of Object.values(books)) {
                const chiave = String(bookData.book_id);
                if (daNonMandare.has(chiave)) { bloccati++; continue; }

                if (ricrea.tutti || ricrea.libri.has(chiave)) {
                    await this._ricreaIlFile(folder, bookData, indice, autori);
                    ricreati++;
                    newFiles.push({ title: bookData.title, count: bookData.highlights.length });
                    totalAdded += bookData.highlights.length;
                    const rif = daRifare.get(chiave);
                    if (rif) rifatti.push({ book_id: rif.book_id });
                    for (const hl of bookData.highlights) {
                        const nome = nomeDurevole(hl);
                        if (scelte.has(nome)) conflittiRisolti.push(nome);
                    }
                    continue;
                }

                const template = this.settings.filenameTemplate || '{{title}}';
                // Anche il rifacimento non tocca mai il file di un altro
                // libro (vedi fileDelLibro).
                const scelto = await this.fileDelLibro(
                    folder, applyFilenameTemplate(template, bookData), bookData,
                    { riscrittura: true, indice, autori });
                const { filename, basename, existing } = scelto;

                if (existing) {
                    const esito = this._rifaiIlFileEsistente(
                        scelto.contenuto, bookData, basename, scelte, notePerNome);
                    await this.app.vault.modify(existing, esito.contenuto);
                    rebuiltFiles.push({ title: bookData.title, count: bookData.highlights.length, ...esito.conti });
                    totalRinnovati += esito.rinnovati;
                    conflittiRisolti.push(...esito.risolti);
                } else {
                    await this.app.vault.create(filename, buildNewFile(bookData, this.settings, basename));
                    registraNellIndice(indice, bookData, filename);
                    newFiles.push({ title: bookData.title, count: bookData.highlights.length });
                    totalAdded += bookData.highlights.length;
                    // Un file nuovo porta il testo del server in ogni blocco:
                    // i conflitti di quelle note sono chiusi per costruzione.
                    for (const hl of bookData.highlights) {
                        const nome = nomeDurevole(hl);
                        if (scelte.has(nome)) conflittiRisolti.push(nome);
                    }
                }

                // Questo comando fa quello che il rifacimento chiesto dalla
                // pagina chiedeva: l'istruzione e' eseguita.
                const rifacimento = daRifare.get(String(bookData.book_id));
                if (rifacimento) {
                    rifatti.push({ book_id: rifacimento.book_id });
                }
            }

            await this.mandaInventario((await this.raccogliLInventario()).file, {
                rifatti, conflitti_risolti: conflittiRisolti,
            });
            await this._ricordaLaRicreazione(ricrea);
            if (ricreati > 0) new obsidian.Notice(t('obsidian.notice.ricreati', { count: ricreati }), 10000);

            notice.hide();
            new ImportSummaryModal(this.app, {
                newFiles, updatedFiles: [], rebuiltFiles, totalAdded,
                renewed: totalRinnovati, resolved: conflittiRisolti.length, blocked: bloccati,
            }).open();
        } catch (err) {
            notice.hide();
            new obsidian.Notice(t('obsidian.notice.generic_error', { message: err.message }), 10000);
            console.error('[Kolibre] Full reimport error:', err);
        }
    }
}

module.exports = KolibreHighlightsPlugin;
