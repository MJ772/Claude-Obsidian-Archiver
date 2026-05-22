#!/usr/bin/env python3
"""
Session Archiver — archives Claude Code JSONL sessions to Brain vault markdown.
Run: python tools/session_archiver.py
Config: archiver_config.json (vault root)
"""
import json
import os
import sys
from datetime import datetime, timezone
from dateutil import parser as dateutil_parser


# ── Config ────────────────────────────────────────────────────────────────────

def load_config(vault_root: str) -> dict:
    """Load archiver_config.json from vault root."""
    config_path = os.path.join(vault_root, 'archiver_config.json')
    if not os.path.exists(config_path):
        print(f"[ERROR] Config not found: {config_path}")
        sys.exit(1)
    with open(config_path, 'r', encoding='utf-8') as f:
        return json.load(f)


def get_vault_root() -> str:
    """Resolve vault root from environment or default."""
    return os.environ.get(
        'BRAIN_VAULT_ROOT',
        os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    )


# ── JSONL Parser ─────────────────────────────────────────────────────────────

def extract_turns(jsonl_path: str, start_line: int = 0) -> list:
    """Extract conversation turns from JSONL file starting at start_line.

    Returns list of turn dicts:
      {'role': 'user', 'content': str, 'timestamp': str}
      {'role': 'tool_result', 'results': list, 'timestamp': str}
      {'role': 'assistant', 'request_id': str, 'blocks': list, 'timestamp': str}
    """
    turns, _ = extract_turns_with_count(jsonl_path, start_line)
    return turns


def extract_turns_with_count(jsonl_path: str, start_line: int = 0) -> tuple:
    """Same as extract_turns but also returns last successfully parsed line index."""
    turns = []
    current_assistant = None
    last_good_line = start_line

    with open(jsonl_path, 'r', encoding='utf-8') as f:
        for line_num, line in enumerate(f):
            if line_num < start_line:
                continue
            line = line.strip()
            if not line:
                last_good_line = line_num + 1
                continue
            try:
                entry = json.loads(line)
                last_good_line = line_num + 1
            except json.JSONDecodeError:
                # Don't advance last_good_line — next run will retry this line
                continue

            entry_type = entry.get('type')

            if entry_type == 'user':
                if current_assistant:
                    turns.append(current_assistant)
                    current_assistant = None

                msg = entry.get('message', {})
                content = msg.get('content', '')
                timestamp = entry.get('timestamp', '')

                if isinstance(content, str) and content.strip():
                    turns.append({
                        'role': 'user',
                        'content': content,
                        'timestamp': timestamp,
                    })
                elif isinstance(content, list):
                    results = [b for b in content if isinstance(b, dict) and b.get('type') == 'tool_result']
                    if results:
                        turns.append({
                            'role': 'tool_result',
                            'results': results,
                            'timestamp': timestamp,
                        })

            elif entry_type == 'assistant':
                request_id = entry.get('requestId', '')
                timestamp = entry.get('timestamp', '')
                blocks = entry.get('message', {}).get('content', [])
                if not isinstance(blocks, list):
                    blocks = []

                if current_assistant and current_assistant.get('request_id') == request_id:
                    current_assistant['blocks'].extend(blocks)
                else:
                    if current_assistant:
                        turns.append(current_assistant)
                    current_assistant = {
                        'role': 'assistant',
                        'request_id': request_id,
                        'timestamp': timestamp,
                        'blocks': list(blocks),
                    }

    if current_assistant:
        turns.append(current_assistant)

    return turns, last_good_line


# ── Formatter ─────────────────────────────────────────────────────────────────

def format_timestamp(ts: str) -> str:
    """Convert ISO timestamp to 'YYYY-MM-DD HH:MM' string."""
    try:
        dt = dateutil_parser.parse(ts)
        return dt.strftime('%Y-%m-%d %H:%M')
    except Exception:
        return ts


def format_turn(turn: dict) -> str:
    """Convert a turn dict to a markdown string."""
    role = turn.get('role')
    if role == 'user':
        return _format_user(turn)
    elif role == 'assistant':
        return _format_assistant(turn)
    elif role == 'tool_result':
        return _format_tool_result(turn)
    return ''


def _format_user(turn: dict) -> str:
    ts = format_timestamp(turn['timestamp'])
    content = turn['content']
    return f"\n## [{ts}] User\n{content}\n"


def _format_assistant(turn: dict) -> str:
    ts = format_timestamp(turn['timestamp'])
    lines = [f"\n## [{ts}] Claude\n"]
    for block in turn.get('blocks', []):
        btype = block.get('type', '')
        if btype == 'thinking':
            thinking = block.get('thinking', '')
            lines.append(
                f"<details>\n<summary>Thinking</summary>\n\n{thinking}\n\n</details>\n"
            )
        elif btype == 'text':
            text = block.get('text', '')
            if text.strip():
                lines.append(text + '\n')
        elif btype == 'tool_use':
            name = block.get('name', 'Unknown')
            tool_input = block.get('input', {})
            input_json = json.dumps(tool_input, indent=2, ensure_ascii=False)
            lines.append(
                f"\n### Tool: {name}\n"
                f"<details>\n<summary>Input</summary>\n\n```json\n{input_json}\n```\n\n</details>\n"
            )
    return '\n'.join(lines)


def _format_tool_result(turn: dict) -> str:
    ts = format_timestamp(turn['timestamp'])
    lines = [f"\n## [{ts}] Tool Result\n"]
    for result in turn.get('results', []):
        tool_id = result.get('tool_use_id', 'unknown')
        content = result.get('content', '')
        if isinstance(content, list):
            content = json.dumps(content, indent=2)
        lines.append(
            f"<details>\n<summary>Result · {tool_id}</summary>\n\n```\n{content}\n```\n\n</details>\n"
        )
    return '\n'.join(lines)


# ── Manifest ──────────────────────────────────────────────────────────────────

def load_manifest(manifest_path: str) -> dict:
    """Load manifest JSON; return empty structure if file does not exist."""
    if os.path.exists(manifest_path):
        with open(manifest_path, 'r', encoding='utf-8') as f:
            return json.load(f)
    return {"last_run": None, "sessions": {}}


def save_manifest(manifest: dict, manifest_path: str) -> None:
    """Write manifest to disk atomically."""
    tmp = manifest_path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)
    os.replace(tmp, manifest_path)


def get_session_info(manifest: dict, session_id: str) -> dict:
    """Return session tracking info; defaults if session is new."""
    return manifest['sessions'].get(session_id, {
        'last_line': 0,
        'output_file': None,
        'date_started': None,
        'last_updated': None,
        'message_count': 0,
        'project': None,
        'status': 'active',
    })


def update_session_info(manifest: dict, session_id: str, info: dict) -> None:
    """Write updated session info into manifest dict (not saved to disk yet)."""
    manifest['sessions'][session_id] = info


# ── Session file writer ───────────────────────────────────────────────────────

_FRONTMATTER_TEMPLATE = """\
---
session_id: {session_id}
project: {project}
date_started: {date_started}
last_updated: {last_updated}
message_count: {message_count}
status: {status}
---

# Session — {date_started} · {project}
"""


def create_session_file(
    path: str,
    session_id: str,
    project: str,
    date_started: str,
    last_updated: str,
    message_count: int = 0,
    status: str = 'active',
) -> None:
    """Create a new session markdown file with YAML frontmatter."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    content = _FRONTMATTER_TEMPLATE.format(
        session_id=session_id,
        project=project,
        date_started=date_started,
        last_updated=last_updated,
        message_count=message_count,
        status=status,
    )
    with open(path, 'w', encoding='utf-8') as f:
        f.write(content)


def append_markdown(path: str, markdown: str) -> None:
    """Append markdown content to an existing session file."""
    with open(path, 'a', encoding='utf-8') as f:
        f.write(markdown)


def update_frontmatter(path: str, last_updated: str, message_count: int, status: str) -> None:
    """Rewrite only the YAML frontmatter fields in an existing session file."""
    with open(path, 'r', encoding='utf-8') as f:
        content = f.read()

    import re

    def replace_field(text, key, value):
        return re.sub(
            rf'^{key}: .*$',
            f'{key}: {value}',
            text,
            flags=re.MULTILINE,
        )

    content = replace_field(content, 'last_updated', last_updated)
    content = replace_field(content, 'message_count', str(message_count))
    content = replace_field(content, 'status', status)

    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(content)
    os.replace(tmp, path)


# ── Session index ─────────────────────────────────────────────────────────────

_INDEX_HEADER = "# Session Index — {project}\n\n| File | Date started | Last updated | Messages | Status | First message |\n|---|---|---|---|---|---|\n"
_INDEX_ROW = "| [{filename}]({filename}) | {date_started} | {last_updated} | {message_count} | {status} | {first_message} |"


def update_session_index(
    index_path: str,
    project: str,
    session_id: str,
    filename: str,
    date_started: str,
    last_updated: str,
    message_count: int,
    status: str,
    first_message: str,
) -> None:
    """Add or update a session row in the project index file."""
    os.makedirs(os.path.dirname(index_path) if os.path.dirname(index_path) else '.', exist_ok=True)

    first_msg_short = first_message[:60].replace('|', '/') + ('...' if len(first_message) > 60 else '')
    new_row = _INDEX_ROW.format(
        filename=filename,
        date_started=date_started,
        last_updated=last_updated,
        message_count=message_count,
        status=status,
        first_message=first_msg_short,
    )

    if not os.path.exists(index_path):
        with open(index_path, 'w', encoding='utf-8') as f:
            f.write(_INDEX_HEADER.format(project=project))
            f.write(new_row + '\n')
        return

    with open(index_path, 'r', encoding='utf-8') as f:
        lines = f.readlines()

    # Replace existing row for this session if present
    updated = False
    for i, line in enumerate(lines):
        if filename in line and '|' in line:
            lines[i] = new_row + '\n'
            updated = True
            break

    if not updated:
        lines.append(new_row + '\n')

    with open(index_path, 'w', encoding='utf-8') as f:
        f.writelines(lines)


# ── Orchestrator ──────────────────────────────────────────────────────────────

def is_claude_running(process_names: list) -> bool:
    """Return True if any Claude Desktop process is running."""
    try:
        import psutil
        running = {p.name().lower() for p in psutil.process_iter(['name'])}
        return any(name.lower() in running for name in process_names)
    except Exception:
        return True  # fail open — don't block if psutil errors


def map_project(project_map: dict, project_dir: str) -> str:
    """Map a Claude Code project dir name to a vault output folder."""
    return project_map.get(project_dir, 'wiki/conversations/other')


def make_session_filename(date_started: str, session_id: str) -> str:
    """Produce 'YYYY-MM-DD-<uuid8>.md' filename."""
    short_id = session_id.split('-')[0]
    return f"{date_started}-{short_id}.md"


def is_session_closed(jsonl_path: str, closed_after_hours: float) -> bool:
    """True if the JSONL file has not been modified in the last closed_after_hours."""
    import time
    age_hours = (time.time() - os.path.getmtime(jsonl_path)) / 3600
    return age_hours > closed_after_hours


def discover_sessions(claude_data_dir: str) -> list:
    """Find all session JSONL files across all project directories.

    Returns list of (project_dir_name, jsonl_path, session_id).
    """
    results = []
    if not os.path.isdir(claude_data_dir):
        return results
    for project_dir in os.listdir(claude_data_dir):
        project_path = os.path.join(claude_data_dir, project_dir)
        if not os.path.isdir(project_path):
            continue
        for fname in os.listdir(project_path):
            if fname.endswith('.jsonl'):
                session_id = fname[:-6]  # strip .jsonl
                jsonl_path = os.path.join(project_path, fname)
                results.append((project_dir, jsonl_path, session_id))
    return results


def process_session(
    session_id: str,
    jsonl_path: str,
    output_dir: str,
    vault_root: str,
    manifest: dict,
    closed_after_hours: float,
) -> dict:
    """Archive one session — parse new turns, write/append to markdown file.

    Returns updated session info dict.
    """
    info = get_session_info(manifest, session_id)
    start_line = info['last_line']

    turns, total_lines = extract_turns_with_count(jsonl_path, start_line=start_line)
    if not turns:
        return info

    date_started = info.get('date_started')
    first_message = ''
    if not date_started:
        for t in turns:
            if t['role'] == 'user':
                date_started = format_timestamp(t['timestamp'])[:10]
                first_message = t.get('content', '')[:60]
                break
        if not date_started:
            date_started = datetime.now(timezone.utc).strftime('%Y-%m-%d')

    if not first_message and not info.get('first_message'):
        for t in turns:
            if t['role'] == 'user':
                first_message = t.get('content', '')[:60]
                break

    abs_output_dir = os.path.join(vault_root, output_dir)
    filename = make_session_filename(date_started, session_id)
    output_path = os.path.join(abs_output_dir, filename)

    last_updated = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')
    status = 'closed' if is_session_closed(jsonl_path, closed_after_hours) else 'active'
    message_count = info.get('message_count', 0) + sum(
        1 for t in turns if t['role'] in ('user', 'assistant')
    )

    if not os.path.exists(output_path):
        create_session_file(
            path=output_path,
            session_id=session_id,
            project=os.path.basename(output_dir),
            date_started=date_started,
            last_updated=last_updated,
            message_count=message_count,
            status=status,
        )
    else:
        update_frontmatter(output_path, last_updated=last_updated,
                           message_count=message_count, status=status)

    for turn in turns:
        md = format_turn(turn)
        if md.strip():
            append_markdown(output_path, md)

    index_path = os.path.join(abs_output_dir, 'index.md')
    project_name = os.path.basename(output_dir)
    update_session_index(
        index_path=index_path,
        project=project_name,
        session_id=session_id,
        filename=filename,
        date_started=date_started,
        last_updated=last_updated,
        message_count=message_count,
        status=status,
        first_message=info.get('first_message', first_message),
    )

    return {
        'last_line': total_lines,
        'output_file': os.path.join(output_dir, filename),
        'date_started': date_started,
        'last_updated': last_updated,
        'message_count': message_count,
        'project': project_name,
        'status': status,
        'first_message': info.get('first_message', first_message),
    }


# ── Git commit ────────────────────────────────────────────────────────────────

def git_commit_archived(vault_root: str, output_files: list) -> None:
    """Stage and commit only the session files written this run."""
    import subprocess
    if not output_files:
        print("[archiver] No new session content to commit.")
        return
    today = datetime.now(timezone.utc).strftime('%Y-%m-%d')
    try:
        abs_paths = [os.path.join(vault_root, f) for f in output_files]
        # Also stage any index.md files in affected directories
        affected_dirs = {os.path.dirname(p) for p in abs_paths}
        index_files = [os.path.join(d, 'index.md') for d in affected_dirs
                       if os.path.exists(os.path.join(d, 'index.md'))]
        subprocess.run(
            ['git', 'add', '--'] + abs_paths + index_files,
            cwd=vault_root, check=True, capture_output=True
        )
        result = subprocess.run(
            ['git', 'diff', '--cached', '--quiet'],
            cwd=vault_root, capture_output=True
        )
        if result.returncode != 0:  # staged changes exist
            subprocess.run(
                ['git', 'commit', '-m', f'archive: session logs {today}'],
                cwd=vault_root, check=True, capture_output=True
            )
            print(f"[archiver] Committed session logs for {today}")
        else:
            print("[archiver] No new session content to commit.")
    except subprocess.CalledProcessError as e:
        print(f"[archiver] Git error: {e}")


# ── Entry point ───────────────────────────────────────────────────────────────

def main():
    vault_root = get_vault_root()
    config = load_config(vault_root)

    if not is_claude_running(config.get('claude_process_names', ['claude.exe'])):
        print("[archiver] Claude Desktop is not running — exiting.")
        sys.exit(0)

    manifest_path = os.path.join(vault_root, config['manifest_path'])
    manifest = load_manifest(manifest_path)
    manifest['last_run'] = datetime.now(timezone.utc).isoformat()

    sessions = discover_sessions(config['claude_data_dir'])
    print(f"[archiver] Found {len(sessions)} session files.")

    written_files = []
    for project_dir, jsonl_path, session_id in sessions:
        output_dir = map_project(config['project_map'], project_dir)
        try:
            prior_info = manifest['sessions'].get(session_id, {})
            updated_info = process_session(
                session_id=session_id,
                jsonl_path=jsonl_path,
                output_dir=output_dir,
                vault_root=vault_root,
                manifest=manifest,
                closed_after_hours=config.get('closed_after_hours', 2),
            )
            update_session_info(manifest, session_id, updated_info)
            if updated_info.get('last_line', 0) != prior_info.get('last_line', 0):
                written_files.append(updated_info['output_file'])
                print(f"[archiver] ✓ {session_id[:8]} → {updated_info['output_file']}")
        except Exception as e:
            print(f"[archiver] ✗ {session_id[:8]}: {e}")

    save_manifest(manifest, manifest_path)
    git_commit_archived(vault_root, written_files)
    print("[archiver] Done.")


if __name__ == '__main__':
    main()
