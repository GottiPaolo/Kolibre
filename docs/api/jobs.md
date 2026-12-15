# Long-running work

Some operations take longer than a request should: converting books,
importing a library, recomputing pages or fingerprints, indexing text.
They do not make you wait. They answer `202 Accepted` at once, with a
**job**, and the work goes on in the background.

## The answer

```sh
curl -X POST https://kolibre.example.org/api/v1/books/bulk-convert \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"book_ids": [43], "target_format": "pdf"}'
```

```json
{
  "job": {
    "id": 128,
    "kind": "book.bulk_convert",
    "lane": "bulk",
    "status": "queued",
    "progress_current": null,
    "progress_total": null,
    "result": null,
    "error_code": null,
    "created_at": "2026-12-01T21:20:00Z"
  }
}
```

(Shortened: the full shape of a job is in `/docs`, under
`GET /api/v1/jobs/{job_id}`.)

## Following a job

Ask `GET /api/v1/jobs/{job_id}` until `status` is final. A few seconds
between two questions is enough.

| `status` | Meaning |
|---|---|
| `scheduled` | Waiting for `run_after_at` (a delay, or the pause between two attempts). |
| `queued` | Waiting for its turn. |
| `running` | At work. `progress_current` and `progress_total` count, when the job can count; `progress_message` says what it is doing. |
| `cancelling` | Asked to stop; it stops at its next check. |
| `succeeded` | Final. `result` says what it did; its shape depends on `kind`. |
| `failed` | Final. `error_code` and `error_message` say why. |
| `cancelled` | Final. |

Jobs run in three lanes (`fast`, `bulk`, `network`), so a long conversion
does not hold up a quick one. A job leaves the history some time after it
ends (`expires_at`).

## Cancelling and retrying

- `POST /api/v1/jobs/{job_id}/cancel`: a waiting job is cancelled at once;
  a running one goes to `cancelling`, then `cancelled`. A finished job stays
  as it is.
- `POST /api/v1/jobs/{job_id}/retry`: a `failed` or `cancelled` job goes
  back in the queue, from the start. Any other job is
  `409 job_not_retryable`.

## Listing jobs

`GET /api/v1/jobs` lists the jobs you can see, newest first. `status` and
`kind` accept several values separated by commas; `library_slug` keeps the
jobs of one library.

Some operations do not start a second job like one already queued or
running: they answer `409 job_already_running`, and `details.job_id` names
the job already there, when it is one you can see. Each operation says in
`/docs` whether it does.
