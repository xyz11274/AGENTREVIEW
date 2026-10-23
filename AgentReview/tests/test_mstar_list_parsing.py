"""Generic string-fence and list slicing remain legal local organization rules."""
from agentreview.research_v2.human_organization import SEED_PATH, organize_source
from agentreview.research_v2.program_validation import validate_program
from test_human_organization import source_for


def test_string_fence_parsing_and_list_slices_preserve_original_spans(tmp_path):
    source = SEED_PATH.read_text()
    source = source[:source.index('    def organize(self, source):')] + '''    def organize(self, source):
        raw = source.fields["value.review"]
        text = raw.strip()
        if text.startswith("```json") and text.endswith("```"):
            text = text[7:-3].strip()
        lines = text.splitlines()
        lines = lines[1:] if lines and lines[0] == "HEADER" else lines
        text = "\\n".join(lines)
        start = raw.find(text)
        return [{"source_id": source.source_id, "field": "value.review",
                 "start": start, "end": start + len(text), "target_roles": ["QUAL"],
                 "group": "parsed", "order": 0}]
'''
    path = tmp_path / 'program.py'
    path.write_text(source)
    assert validate_program(path, require_bubblewrap=True,
                            memory_runtime={'source_mode': 'human'}, seed_kind='evolved') == []
    fixture = source_for({'review': '```json\nHEADER\nExact human reference\n```'})
    items = organize_source(fixture, path, require_bubblewrap=True, allow_offline_fixture=True)
    assert len(items) == 1 and items[0]['text'] == 'Exact human reference'
    assert fixture['fields']['value.review'][items[0]['start']:items[0]['end']] == items[0]['text']
