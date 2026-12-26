import { createBrowserRouter } from 'react-router-dom'
import { lazyWithReload } from '@/lib/lazyWithReload'
import { Layout } from '@/components/Layout'
// Non lazy come le pagine qui sotto: è solo un redirect che apre la modale
// Impostazioni (vedi SettingsRoute.tsx), non vale una chunk a parte.
import { SettingsRoute } from '@/pages/Settings/SettingsRoute'

// Ogni pagina è la sua chunk: al primo avvio il browser scarica solo
// Layout + la pagina su cui si atterra, non l'intero bundle (Statistiche
// con chart.js, la libreria con la tabella virtualizzata, ecc.) — vedi
// Suspense in Layout.tsx per il fallback di caricamento.
// La pagina che apre l'indirizzo di una nota (`/{biblioteca}/{id}/n/{nota}`):
// non si guarda, si attraversa — chiede al server dove porta e ci va.
const ApriIndirizzo = lazyWithReload(() => import('@/pages/ApriIndirizzo').then((m) => ({ default: m.ApriIndirizzo })))
const LibraryPage = lazyWithReload(() => import('@/pages/Library/LibraryPage').then((m) => ({ default: m.LibraryPage })))
const BookDetailPage = lazyWithReload(() => import('@/pages/BookDetail/BookDetailPage').then((m) => ({ default: m.BookDetailPage })))
const BookStatsPage = lazyWithReload(() => import('@/pages/BookStats/BookStatsPage').then((m) => ({ default: m.BookStatsPage })))
const BookMapPage = lazyWithReload(() => import('@/pages/BookStats/BookMapPage').then((m) => ({ default: m.BookMapPage })))
const AuthorsPage = lazyWithReload(() => import('@/pages/Authors/AuthorsPage').then((m) => ({ default: m.AuthorsPage })))
const AuthorDetailPage = lazyWithReload(() => import('@/pages/Authors/AuthorDetailPage').then((m) => ({ default: m.AuthorDetailPage })))
const SeriesPage = lazyWithReload(() => import('@/pages/Series/SeriesPage').then((m) => ({ default: m.SeriesPage })))
const EntitiesPage = lazyWithReload(() => import('@/pages/Entities/EntitiesPage').then((m) => ({ default: m.EntitiesPage })))
const AnnotationsPage = lazyWithReload(() => import('@/pages/Annotations/AnnotationsPage').then((m) => ({ default: m.AnnotationsPage })))
const VocabularyPage = lazyWithReload(() => import('@/pages/Vocabulary/VocabularyPage').then((m) => ({ default: m.VocabularyPage })))
const StatisticsPage = lazyWithReload(() => import('@/pages/Statistics/StatisticsPage').then((m) => ({ default: m.StatisticsPage })))
const InterventionsPage = lazyWithReload(() => import('@/pages/Interventions/InterventionsPage').then((m) => ({ default: m.InterventionsPage })))
const ImportPage = lazyWithReload(() => import('@/pages/Ingest/ImportPage').then((m) => ({ default: m.ImportPage })))
const AppuntiPage = lazyWithReload(() => import('@/pages/Appunti/AppuntiPage').then((m) => ({ default: m.AppuntiPage })))
const LibroDegliAppunti = lazyWithReload(() => import('@/pages/Appunti/LibroDegliAppunti').then((m) => ({ default: m.LibroDegliAppunti })))
const DevicesPage = lazyWithReload(() => import('@/pages/Devices/DevicesPage').then((m) => ({ default: m.DevicesPage })))
const DeviceDetailPage = lazyWithReload(() => import('@/pages/Devices/DeviceDetailPage').then((m) => ({ default: m.DeviceDetailPage })))
const TrashPage = lazyWithReload(() => import('@/pages/Trash/TrashPage').then((m) => ({ default: m.TrashPage })))

// Non con `lazyWithReload` come le altre: è la pagina che si mostra quando
// qualcosa non si trova, e farla dipendere da un file da scaricare vuol dire
// che con la rete malferma non appare nemmeno lei.
import { IndirizzoSbagliato } from '@/pages/IndirizzoSbagliato'

export const router = createBrowserRouter([
  {
    path: '/',
    element: <Layout />,
    children: [
      { index: true, element: <LibraryPage /> },
      // Un autore per id (`authors.id`), non per nome: e' anche il suo
      // indirizzo condivisibile.
      { path: 'autori', element: <AuthorsPage /> },
      { path: 'autori/:id', element: <AuthorDetailPage /> },
      { path: 'serie', element: <SeriesPage /> },
      { path: 'entita', element: <EntitiesPage /> },
      // Il cestino dei libri. Sta sotto `libri`, che e' gia' un nome
      // riservato (non puo' essere la cartella di una biblioteca): una pagina
      // nuova di primo livello avrebbe chiesto un nome riservato in piu'.
      { path: 'libri/cestino', element: <TrashPage /> },
      { path: 'annotazioni', element: <AnnotationsPage /> },
      { path: 'vocabolario', element: <VocabularyPage /> },
      { path: 'appunti', element: <AppuntiPage /> },
      // L'id del libro sta nella query (`?id=`).
      { path: 'appunti/libro', element: <LibroDegliAppunti /> },
      { path: 'dispositivi', element: <DevicesPage /> },
      { path: 'dispositivi/:id', element: <DeviceDetailPage /> },
      { path: 'statistiche', element: <StatisticsPage /> },
      { path: 'interventi', element: <InterventionsPage /> },
      { path: 'importa', element: <ImportPage /> },
      { path: 'impostazioni', element: <SettingsRoute /> },
      // **Gli indirizzi di biblioteche, libri e note** (Kolibre 2.0, Q7 e
      // Q9): `/{biblioteca}`, `/{biblioteca}/{id}`,
      // `/{biblioteca}/{id}/n/{id della nota}`. Sono anche gli indirizzi
      // condivisibili, e stanno DENTRO il guscio dell'applicazione, quindi
      // dietro l'accesso, di proposito: un link del genere nasce per essere
      // aperto da un browser che magari non ha una sessione, e l'ordine
      // giusto è prima entrare, poi andare a cercare dove porta.
      //
      // Le rotte qui sopra hanno un primo pezzo fisso e vincono su queste:
      // per questo i loro nomi non possono essere la cartella di una
      // biblioteca (`NOMI_RISERVATI` nel backend, con una prova che legge
      // questo file).
      { path: ':library', element: <LibraryPage /> },
      { path: ':library/:id', element: <BookDetailPage /> },
      { path: ':library/:id/n/:nota', element: <ApriIndirizzo /> },
      // Le statistiche di un libro (fase di analisi, A3).
      { path: ':library/:id/statistiche', element: <BookStatsPage /> },
      { path: ':library/:id/statistiche/mappa', element: <BookMapPage /> },
      // Ultima, e dentro il Layout di proposito: chi arriva su un indirizzo
      // che non esiste deve restare DENTRO l'applicazione — con la barra
      // laterale, la ricerca e tutto il resto — invece di trovarsi in una
      // pagina nuda da cui l'unica via è il tasto indietro.
      { path: '*', element: <IndirizzoSbagliato /> },
    ],
  },
])
