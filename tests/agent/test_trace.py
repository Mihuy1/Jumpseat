"""A trace that can't be written must not stop the Request, or keep what had to be concealed."""
import errno

from jumpseat.agent.trace import Trace


def test_a_trace_that_cannot_be_written_is_logged_once_and_can_still_be_concealed(tmp_path, monkeypatch, caplog):
    trace = Trace(tmp_path)
    trace.write("request", request="my password is hunter2")

    def full(*_):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(trace._file, "write", full)
    trace.write("decision")
    trace.write("result")
    assert caplog.text.count("trace can’t be written") == 1 and "OSError" in caplog.text
    assert "hunter2" in trace.path.read_text()
    trace.conceal()
    trace.close()
    assert "hunter2" not in trace.path.read_text()


def test_a_trace_that_cannot_be_opened_is_logged(tmp_path, caplog):
    (tmp_path / "runs").write_text("a file where the folder should be")
    trace = Trace(tmp_path / "runs")
    trace.write("request")
    trace.close()
    assert trace.path is None and "FileExistsError" in caplog.text
