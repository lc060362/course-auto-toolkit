from ucloud_tools.study_watch import parse_duration, parse_score


def test_duration_parser_requires_requested_course_label_when_given():
    report = "Course A\n学习时长 01:12:03\nCourse B\n学习时长 00:45:00"
    assert parse_duration(report, "Course B") == 45 * 60
    assert parse_duration(report, "Missing course") is None
    assert parse_duration("本教材时长：已学 02:03:04") == 2 * 3600 + 3 * 60 + 4


def test_duration_parser_rejects_out_of_range_minutes_and_seconds():
    assert parse_duration("Duration 00:65:00") is None
    assert parse_duration("Duration 00:00:88") is None


def test_score_parser():
    assert parse_score("【综合成绩】当前 97.5 分") == 97.5
    assert parse_score("grade unavailable") is None
