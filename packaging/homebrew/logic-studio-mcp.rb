# Unpublished Homebrew formula template.
# Replace the placeholders before putting this file in a Homebrew tap.
# See packaging/homebrew/README.md.
class LogicStudioMcp < Formula
  desc "MCP server for controlling Logic Pro without keystrokes"
  homepage "https://github.com/jsookikian/logic-studio-mcp"
  url "https://github.com/jsookikian/logic-studio-mcp/archive/refs/tags/v0.1.0.tar.gz"
  sha256 "REPLACE_WITH_RELEASE_TARBALL_SHA256"
  version "0.1.0"
  # Add a license line once the project owner has chosen a license.

  depends_on :macos
  depends_on "uv" => :build
  depends_on "python@3.12"

  def install
    ENV["UV_CACHE_DIR"] = (buildpath/".uv-cache").to_s
    ENV["UV_PYTHON_DOWNLOADS"] = "never"
    python = Formula["python@3.12"].opt_bin/"python3.12"
    system "uv", "venv", "--python", python, libexec/"venv"
    system "uv", "pip", "install", "--python", libexec/"venv/bin/python", buildpath
    bin.install_symlink libexec/"venv/bin/logic-studio-mcp"
  end

  def caveats
    <<~EOS
      Run logic-studio-mcp doctor to check the setup.
      Grant Accessibility permission to the application that launches the server.
      See docs/CLIENTS.md for MCP client configuration.
    EOS
  end

  test do
    assert_match "logic-studio-mcp", shell_output("#{bin}/logic-studio-mcp --help")
  end
end
