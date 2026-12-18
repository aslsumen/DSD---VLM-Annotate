"""Zero-trust Step 0: canceled searches are identifiable without breaking Search.status."""

from __future__ import annotations

from tests.test_searches import (
    _create_dev_dataset,
    _launch_search,
    _search_detail,
    _upload_dataset_video,
)


def test_all_canceled_search_counts_canceled_videos_but_keeps_failed_status(client) -> None:
    dataset = _create_dev_dataset(client, "Canceled display")
    for index in range(2):
        _upload_dataset_video(client, dataset["id"], f"clip{index}.mp4")
    search = _launch_search(client, dataset["id"])
    assert _search_detail(client, search["id"])["canceled_videos"] == 0
    canceled = client.post(f"/api/v1/datasets/{dataset['id']}/searches/{search['id']}/cancel")
    assert canceled.status_code == 200, canceled.text
    body = canceled.json()
    # API compatibility: status remains failed with the legacy error message,
    # while the additive count lets the UI show "Canceled" and keep retry.
    assert body["status"] == "failed"
    assert body["failed_videos"] == 2 and body["canceled_videos"] == 2
    assert body["error_message"] == "Job canceled"
    assert all(row["error_message"] == "Job canceled" for row in body["videos"])
    detail = _search_detail(client, search["id"])
    assert detail["status"] == "failed" and detail["canceled_videos"] == 2
    listed = client.get(f"/api/v1/datasets/{dataset['id']}/searches").json()
    assert listed[0]["status"] == "failed" and listed[0]["canceled_videos"] == 2

    restarted = client.post(f"/api/v1/datasets/{dataset['id']}/searches/{search['id']}/retry")
    assert restarted.status_code == 202, restarted.text
    reopened = restarted.json()
    assert reopened["status"] == "queued"
    assert reopened["queued_videos"] == 2 and reopened["failed_videos"] == 0
    assert reopened["canceled_videos"] == 0
