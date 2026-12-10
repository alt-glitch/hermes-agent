# The developer shell: Python 3.14, uv, git and the pm tools; uv uses this Python, never a download.
{ pkgs, hermes }:
pkgs.mkShell {
  packages = [ pkgs.python314 pkgs.uv pkgs.git ] ++ builtins.attrValues (pkgs.lib.getAttrs
    (builtins.filter (name: hermes.tools ? ${name}) [ "ripgrep" "node" "ffmpeg" ]) hermes.tools);
  env = {
    UV_PYTHON = "${pkgs.python314}/bin/python3";
    UV_PYTHON_DOWNLOADS = "never";
    SSL_CERT_FILE = "${pkgs.cacert}/etc/ssl/certs/ca-bundle.crt";
  };
  shellHook = ''
    echo "Hermes dev shell: uv sync --group dev, then uv run hermes"
  '';
}
