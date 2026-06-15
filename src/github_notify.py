"""GitHub Issues로 알림 생성"""
import os
import requests
import json


def create_issue(title: str, body: str, labels: list[str] | None = None) -> bool:
    """GitHub REST API로 Issue 생성"""
    token = os.environ.get('GITHUB_TOKEN', '')
    repo = os.environ.get('GITHUB_REPOSITORY', '')

    if not token or not repo:
        print(f"[알림 - GitHub Issue 미생성]\n제목: {title}\n\n{body[:500]}")
        return False

    headers = {
        'Authorization': f'token {token}',
        'Accept': 'application/vnd.github.v3+json',
        'Content-Type': 'application/json',
    }
    payload = {
        'title': title,
        'body': body,
        'labels': labels or [],
    }
    url = f'https://api.github.com/repos/{repo}/issues'
    try:
        resp = requests.post(url, headers=headers, json=payload, timeout=30)
        if resp.status_code == 201:
            issue = resp.json()
            print(f"Issue 생성 완료: #{issue['number']} {issue['html_url']}")
            return True
        else:
            print(f"Issue 생성 실패: {resp.status_code} {resp.text[:200]}")
            return False
    except Exception as e:
        print(f"Issue 생성 오류: {e}")
        return False


def ensure_labels(labels_to_create: list[dict]) -> None:
    """없는 레이블 생성 (색상 포함)"""
    token = os.environ.get('GITHUB_TOKEN', '')
    repo = os.environ.get('GITHUB_REPOSITORY', '')
    if not token or not repo:
        return

    headers = {
        'Authorization': f'token {token}',
        'Accept': 'application/vnd.github.v3+json',
    }
    base_url = f'https://api.github.com/repos/{repo}/labels'

    existing = set()
    try:
        resp = requests.get(base_url, headers=headers, timeout=15)
        if resp.status_code == 200:
            existing = {l['name'] for l in resp.json()}
    except Exception:
        pass

    for label in labels_to_create:
        if label['name'] not in existing:
            try:
                requests.post(base_url, headers=headers, json=label, timeout=15)
            except Exception:
                pass
