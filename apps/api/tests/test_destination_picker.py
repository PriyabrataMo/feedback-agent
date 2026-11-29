"""
What the destination picker and its card ask of the API: every repository a token can open issues in (paged, sorted,
none it may only read), a repository's labels on their own, a "Check access" that says what it checked, and a test
issue that is opened with the destination's labels and closed again, in the delivery log as a test. respx stands in for
GitHub and Linear.
"""

import json

import httpx
import pytest
import respx
from tenancy_kit import World
from test_integrations import _connection, _destination

from app.integrations import connections, github, manage
from app.state import Services
from app.tenancy.dashboard_auth import Actor, org_access
from app.tenancy.errors import Invalid

GH = "https://api.github.com"
LINEAR = "https://api.linear.app/graphql"
PUSH = {"admin": False, "push": True, "pull": True}


async def _admin(services: Services, world: World):
    actor = Actor(world.a.user_id, world.a.email, None, None, "")
    return actor, await org_access(services, actor, world.a.org_id, "admin")


def _repo(n: int, name: str, **extra) -> dict:
    return {"id": n, "full_name": name, "has_issues": True, "permissions": PUSH, **extra}


def _paged(pages: list[list[dict]], seen: list[int] | None = None):
    def answer(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params.get("page", 1))
        if seen is not None:
            seen.append(page)
        assert request.url.params["per_page"] == "100"
        return httpx.Response(200, json=pages[page - 1] if page <= len(pages) else [])

    return answer


async def test_a_token_lists_every_repository_it_can_push_to_past_the_first_page_sorted() -> None:
    first = [_repo(i, f"acme/lib-{i:03}") for i in range(100)]
    second = [
        _repo(200, "Acme/Zeta"),
        _repo(201, "acme/read-only", permissions={"admin": False, "push": False, "pull": True}),
        _repo(202, "acme/admin-only", permissions={"admin": True, "push": False, "pull": True}),
        _repo(203, "acme/no-issues", has_issues=False),
        _repo(204, "acme/Alpha"),
    ]
    seen: list[int] = []
    with respx.mock:
        respx.get(f"{GH}/user/repos").mock(side_effect=_paged([first, second], seen))
        async with httpx.AsyncClient() as client:
            repos = await github.list_repos(client, "t", app=False)
    assert seen == [1, 2]  # a short page is the last
    names = [r["name"] for r in repos]
    assert names == sorted(names, key=str.lower)
    assert names[:2] == ["acme/admin-only", "acme/Alpha"] and names[-1] == "Acme/Zeta"
    assert "acme/read-only" not in names and "acme/no-issues" not in names
    assert len(repos) == 103 and {"id": "204", "name": "acme/Alpha"} in repos


async def test_the_listing_stops_at_five_pages() -> None:
    full = [_repo(i, f"acme/r{i}") for i in range(100)]
    seen: list[int] = []
    with respx.mock:
        respx.get(f"{GH}/user/repos").mock(side_effect=_paged([full] * 9, seen))
        async with httpx.AsyncClient() as client:
            repos = await github.list_repos(client, "t", app=False)
    assert seen == [1, 2, 3, 4, 5] and len(repos) == 500


async def test_an_app_installation_lists_its_repositories_a_page_at_a_time() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params.get("page", 1))
        repos = [_repo(i, f"acme/r{i:03}") for i in range(100)] if page == 1 else [_repo(7, "a/b")]
        return httpx.Response(200, json={"total_count": 101, "repositories": repos})

    with respx.mock:
        respx.get(f"{GH}/installation/repositories").mock(side_effect=answer)
        async with httpx.AsyncClient() as client:
            repos = await github.list_repos(client, "t", app=True)
    assert len(repos) == 101 and repos[0]["name"] == "a/b"


async def test_a_repositorys_labels_are_read_without_listing_every_repository_again(
    services: Services, world: World
) -> None:
    _, access = await _admin(services, world)
    conn = await _connection(services, world, "github")
    with respx.mock:
        repos = respx.get(f"{GH}/user/repos").respond(200, json=[_repo(1, "acme/shop")])
        respx.get(f"{GH}/repos/acme/shop/labels").respond(200, json=[{"name": "bug"}])
        async with httpx.AsyncClient() as client:
            listed = await connections.options(services, access, conn["_id"], {}, client)
            labels = await connections.options(
                services, access, conn["_id"], {"repo": "acme/shop"}, client
            )
    assert listed == {"repos": [{"id": "1", "name": "acme/shop"}], "labels": []}
    assert labels == {"labels": [{"id": "bug", "name": "bug"}]}
    assert repos.call_count == 1


async def test_check_access_says_which_repository_or_team_it_reached(
    services: Services, world: World
) -> None:
    actor, access = await _admin(services, world)
    gh = await _destination(services, world, "github", repo="acme/shop", labels=[])
    lin = await _destination(services, world, "linear", team_id="team-1", team_name="Engineering")
    with respx.mock:
        respx.get(f"{GH}/repos/acme/shop/labels").respond(200, json=[])
        respx.post(LINEAR).respond(
            200,
            json={"data": {"viewer": {"name": "A"}, "organization": {"id": "o", "name": "Acme"}}},
        )
        async with httpx.AsyncClient() as client:
            for dest in (gh, lin):
                assert (
                    await manage.test(
                        services, actor, access, world.a.project_id, dest["_id"], client
                    )
                )["ok"]
    shown = {
        d["kind"]: d["health"]["lastTest"]
        for d in (await manage.overview(services, access, world.a.project_id))["destinations"]
    }
    assert shown["github"]["target"] == "acme/shop"
    assert shown["linear"]["target"] == "Engineering"


async def test_a_github_test_issue_is_opened_with_the_labels_closed_and_logged(
    services: Services, world: World
) -> None:
    actor, access = await _admin(services, world)
    dest = await _destination(services, world, "github", repo="acme/shop", labels=["showbug"])
    with respx.mock:
        made = respx.post(f"{GH}/repos/acme/shop/issues").respond(
            201, json={"number": 7, "html_url": "https://github.com/acme/shop/issues/7"}
        )
        closed = respx.patch(f"{GH}/repos/acme/shop/issues/7").respond(200, json={"number": 7})
        async with httpx.AsyncClient() as client:
            result = await manage.test_issue(
                services, actor, access, world.a.project_id, dest["_id"], client
            )
    sent = json.loads(made.calls[0].request.content)
    assert sent["title"] == "Showbug test issue" and sent["labels"] == ["showbug"]
    assert json.loads(closed.calls[0].request.content)["state"] == "closed"
    assert result["ok"] and result["closed"] and result["error"] is None
    assert result["externalId"] == "acme/shop#7"
    assert result["url"] == "https://github.com/acme/shop/issues/7"
    [row] = await world.raw["deliveries"].find({"test": True}).to_list(None)
    assert row["test_kind"] == "issue" and row["status"] == "succeeded"
    assert (row["external_id"], row["external_url"]) == (result["externalId"], result["url"])
    # Nothing a report would do: no session's ticket, no retry into the queue.
    assert row["session_id"] == "test"


async def test_a_linear_test_issue_goes_to_the_team_with_its_labels_and_project_and_is_archived(
    services: Services, world: World
) -> None:
    actor, access = await _admin(services, world)
    dest = await _destination(
        services,
        world,
        "linear",
        team_id="team-1",
        team_name="Engineering",
        label_ids=["lab-1"],
        linear_project_id="prj-1",
    )
    calls: list[dict] = []

    def answer(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        if "issueCreate" in body["query"]:
            issue = {
                "id": body["variables"]["input"]["id"],
                "identifier": "ENG-9",
                "url": "https://linear.app/a/issue/ENG-9",
            }
            return httpx.Response(
                200, json={"data": {"issueCreate": {"success": True, "issue": issue}}}
            )
        return httpx.Response(200, json={"data": {"issueArchive": {"success": True}}})

    with respx.mock:
        respx.post(LINEAR).mock(side_effect=answer)
        async with httpx.AsyncClient() as client:
            result = await manage.test_issue(
                services, actor, access, world.a.project_id, dest["_id"], client
            )
    sent = calls[0]["variables"]["input"]
    assert sent["title"] == "Showbug test issue" and sent["teamId"] == "team-1"
    assert sent["labelIds"] == ["lab-1"] and sent["projectId"] == "prj-1"
    assert calls[1]["variables"]["id"] == sent["id"]  # the issue it just made is archived
    assert result["ok"] and result["closed"] and result["externalId"] == "ENG-9"


async def test_a_test_issue_that_could_not_be_closed_still_says_where_it_is(
    services: Services, world: World
) -> None:
    actor, access = await _admin(services, world)
    dest = await _destination(services, world, "github", repo="acme/shop", labels=[])
    with respx.mock:
        respx.post(f"{GH}/repos/acme/shop/issues").respond(
            201, json={"number": 3, "html_url": "https://github.com/acme/shop/issues/3"}
        )
        respx.patch(f"{GH}/repos/acme/shop/issues/3").respond(403, json={"message": "no"})
        async with httpx.AsyncClient() as client:
            result = await manage.test_issue(
                services, actor, access, world.a.project_id, dest["_id"], client
            )
    assert result["ok"] and not result["closed"]
    assert result["url"] == "https://github.com/acme/shop/issues/3"
    assert "close" in (result["closeError"] or "")


async def test_a_refused_test_issue_is_reported_and_logged_as_failed(
    services: Services, world: World
) -> None:
    actor, access = await _admin(services, world)
    dest = await _destination(services, world, "github", repo="acme/shop", labels=[])
    with respx.mock:
        respx.post(f"{GH}/repos/acme/shop/issues").respond(403, json={"message": "no"})
        async with httpx.AsyncClient() as client:
            result = await manage.test_issue(
                services, actor, access, world.a.project_id, dest["_id"], client
            )
    assert not result["ok"] and result["code"] == 403
    assert "Give it Issues: Read and write." in result["error"]
    [row] = await world.raw["deliveries"].find({"test": True}).to_list(None)
    assert row["status"] == "dead" and "Issues: Read and write" in row["last_error"]


async def test_a_webhook_has_no_test_issue(services: Services, world: World) -> None:
    actor, access = await _admin(services, world)
    hook = await _destination(
        services, world, "webhook", url="https://hooks.example/in", events=["session.completed"]
    )
    async with httpx.AsyncClient() as client:
        with pytest.raises(Invalid):
            await manage.test_issue(
                services, actor, access, world.a.project_id, hook["_id"], client
            )
