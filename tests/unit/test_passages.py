from core.passages import overlap_length, running_header_length


def test_the_repeated_start_of_the_next_passage_is_found() -> None:
    prev = "Leave is paid. Unused days carry over into the next year up to five days."
    cur = "Unused days carry over into the next year up to five days. Parental leave is sixteen weeks."
    n = overlap_length(prev, cur)
    assert cur[:n] == "Unused days carry over into the next year up to five days."


def test_no_overlap_means_zero_and_tiny_coincidences_do_not_count() -> None:
    assert overlap_length("First passage ends here.", "A completely new passage starts.") == 0
    assert overlap_length("It ends with the end.", "the end. And then more words follow") == 0  # under 20 characters
    assert overlap_length("", "anything") == 0


def test_a_header_shared_by_enough_pages_is_found() -> None:
    pages = [f"Acme Corp Confidential Page {n} text about topic {n} and more words" for n in range(1, 6)]
    n = running_header_length(pages)
    assert pages[0][:n] == "Acme Corp Confidential Page"


def test_no_header_when_pages_do_not_share_one() -> None:
    assert running_header_length(["One two three four", "Five six seven eight", "Nine ten eleven twelve"]) == 0
    assert running_header_length(["Same start here now", "Same start here now"]) == 0  # fewer than three pages
    assert running_header_length([]) == 0
