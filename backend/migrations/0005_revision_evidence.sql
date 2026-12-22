ALTER TABLE doc_annotations ADD COLUMN proposal_origin_verified INTEGER NOT NULL DEFAULT 1;

UPDATE doc_revision_items
SET search_text = trim(
  search_text || char(10)
  || coalesce(json_extract(detail_json, '$.instruction'), '') || char(10)
  || coalesce(json_extract(detail_json, '$.instruction_before'), '') || char(10)
  || coalesce(json_extract(detail_json, '$.instruction_after'), '') || char(10)
  || coalesce(json_extract(detail_json, '$.note'), '') || char(10)
  || CASE json_type(detail_json, '$.title')
       WHEN 'text' THEN json_extract(detail_json, '$.title')
       WHEN 'object' THEN coalesce(json_extract(detail_json, '$.title.before'), '') || char(10)
                         || coalesce(json_extract(detail_json, '$.title.after'), '')
       ELSE '' END || char(10)
  || coalesce((
    SELECT group_concat(coalesce(json_extract(value, '$.before'), '') || char(10)
                     || coalesce(json_extract(value, '$.after'), ''), char(10))
    FROM json_each(doc_revision_items.detail_json, '$.changes')
  ), '')
);

INSERT INTO doc_revision_items(event_id,action,contributes,detail_json)
SELECT e.id,'snapshot',0,json_object('snapshot_id',e.snapshot_id)
FROM doc_revision_events e
WHERE e.action='snapshot' AND NOT EXISTS (SELECT 1 FROM doc_revision_items i WHERE i.event_id=e.id);
