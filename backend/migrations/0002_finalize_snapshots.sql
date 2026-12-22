-- Retain legacy finalized documents as explicit finalized snapshots without altering content or fabricating timestamps.

CREATE INDEX IF NOT EXISTS idx_doc_snapshots_doc_trigger_ver
  ON doc_snapshots(doc_id, trigger, version_no DESC);

INSERT INTO doc_snapshots (
  id,
  doc_id,
  version_no,
  trigger,
  title,
  content_md,
  base_content_md,
  doc_json,
  meta_json,
  created_at
)
SELECT
  'snap_' || lower(hex(randomblob(16))),
  d.id,
  (SELECT COALESCE(MAX(s.version_no), 0) + 1 FROM doc_snapshots s WHERE s.doc_id = d.id),
  'finalized',
  d.title,
  d.content_md,
  d.base_content_md,
  d.doc_json,
  '{"summary":"旧版定稿留存","legacy_backfill":true}',
  strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now')
FROM docs d
WHERE d.status = 'finalized'
  AND NOT EXISTS (
    SELECT 1 FROM doc_snapshots s
    WHERE s.doc_id = d.id AND s.trigger = 'finalized'
  );
