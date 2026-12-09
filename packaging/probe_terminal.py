"""CI check of the Claude Code setup window: opens it the way the button does, with a stand-in
command that writes whether it got a real terminal (keyboard input, not a file or a pipe), then
stays open a while for a screenshot.

    python packaging/probe_terminal.py OUT      (Windows: run with pythonw, like the app)
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ai_usage import claude_setup  # noqa: E402


def main(out):
    out = Path(out).resolve()
    out.unlink(missing_ok=True)
    if os.name == 'nt':
        text = f"$log = '{out}.log'; 'started' | Out-File -Encoding ascii $log; try {{ $ErrorActionPreference = 'Stop'; $Host.UI.RawUI.WindowTitle = 'AI Usage probe'; Add-Type -Name K -Namespace P -MemberDefinition '[DllImport(\"kernel32.dll\")] public static extern System.IntPtr GetConsoleWindow(); [DllImport(\"user32.dll\")] public static extern bool IsWindowVisible(System.IntPtr h);'; $h = [P.K]::GetConsoleWindow(); 'in=' + [Console]::IsInputRedirected + ' out=' + [Console]::IsOutputRedirected + ' window=' + $h + ' visible=' + [P.K]::IsWindowVisible($h) | Out-File -Encoding ascii '{out}' }} catch {{ 'error: ' + $_ | Out-File -Append -Encoding ascii $log }}; Write-Host 'AI Usage probe'; Start-Sleep 40; exit"
    else:
        text = f"{{ [ -t 0 ] && echo in=tty || echo in=redirected; }} > '{out}'; echo 'AI Usage probe'; sleep 40; exit"
    opened = claude_setup.open_terminal(text)
    out.with_suffix('.opened').write_text(str(opened))
    return 0 if opened else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1]))
