from urllib.parse import parse_qsl, urlsplit
import pytest
from eda_ai_client import EdaAiClient, EdaAiError, StageSession


def test_verbatim_scoped_mentions(monkeypatch):
    client = EdaAiClient()
    session = StageSession(client, {"global_route": "s/1"})
    with pytest.raises(ValueError):
        session.mentions("U")
    calls = []
    scope = dict(snapshot_id="s/1", stage="global_route")
    names = {r"core.block[2]/FF\[1\]": "i1", "u two": "i2"}

    def read(paths):
        calls.append(paths)
        rows = []
        for path in paths:
            assert path.startswith("/snapshots/s%2F1/objects?")
            q = dict(parse_qsl(urlsplit(path).query))
            n = q["name"]
            objects = [dict(name=n, object_id=names[n])] if n in names else []
            data = dict(
                snapshot=scope,
                snapshot_id="s/1",
                filters=q,
                objects=objects,
                count=len(objects),
                returned=len(objects),
                truncated=False,
            )
            rows.append(
                dict(
                    contract_version="0.2",
                    tool="list_objects",
                    status="available",
                    missing=[],
                    scope=scope,
                    data=data,
                )
            )
        return dict(results=rows, failed_query_count=0)

    monkeypatch.setattr(client, "read_batch", read)
    q = r'不要跑 core.block[2]/FF\[1\]，请查 "u two" 和 "u two"。'
    result = session.mentions(q, stage="global_route")
    assert result["status"] == "needs_investigation" and "answer" not in result
    assert [q[m["start"] : m["end"]] for m in result["mentions"]] == [*names, "u two"]
    assert [m["object_id"] for m in result["mentions"]] == ["i1", "i2", "i2"]
    assert len(calls) == 1 and len(calls[0]) == 2
    for bad in ('"unclosed', "", " ".join(map(str, range(21)))):
        assert not session.mentions(bad, stage="global_route")["mentions"]
    assert len(calls) == 1
    for change in (
        dict(count=2),
        dict(truncated=True),
        dict(objects=[dict(name="other", object_id="i")]),
    ):

        def faulty(paths):
            packet = read(paths)
            packet["results"][-1]["data"].update(change)
            return packet

        monkeypatch.setattr(client, "read_batch", faulty)
        assert not session.mentions(q, stage="global_route")["mentions"]
    monkeypatch.setattr(client, "read_batch", read)
    scope.update(stage="finish")
    with pytest.raises(EdaAiError):
        session.mentions(q, stage="global_route", kind="pin")


def test_cli_never_claims_mentioned_objects_as_answers(monkeypatch, capsys):
    from eda_ai_client.facts_cli import main

    def found(self, question, kind):
        assert self.current == "place" and kind == "net" and question == "N1"
        return dict(status="needs_investigation", mentions=[dict(name=question)])

    monkeypatch.setattr(StageSession, "mentions", found)
    args = ["--stage", "place=p", "--current", "place", "--kind", "net"]
    assert main(args + ["--mentions", "N1"]) == 2
    assert "needs_investigation" in capsys.readouterr().out
    assert main(args + ["--ask", "N1"]) == 1
    assert main(args + ["--mentions", "N1", "--save", "unused"]) == 1
