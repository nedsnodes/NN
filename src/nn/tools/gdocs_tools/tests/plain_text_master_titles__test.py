"""tools__contract, section 2: nn-gdocs tells by a doc's title that it holds a file's exact source, and then leaves # as typed."""

from nn.pinfo.docs_system.plain_text_masters_export.plain_text_masters_export import PLAIN_TEXT_MASTERS


def test_every_plain_text_master_has_a_title_that_nn_gdocs_recognizes() -> None:
    assert PLAIN_TEXT_MASTERS
    assert [title for title in PLAIN_TEXT_MASTERS if not title.endswith(("__prompt", "__instructions", "__messages"))] == []
