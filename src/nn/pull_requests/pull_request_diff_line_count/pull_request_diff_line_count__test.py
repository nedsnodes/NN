from nn.pull_requests.pull_request_diff_line_count.pull_request_diff_line_count import count_pull_request_diff_lines


def test_counts_added_and_removed_lines():
    assert count_pull_request_diff_lines("+a\n+b\n-c\n") == {"added": 2, "removed": 1}
