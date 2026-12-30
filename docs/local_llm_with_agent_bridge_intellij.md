# Local LLM in IntelliJ IDEA (Ollama + OpenCode)

This file was first a prompt for an AI agent. It now records what was done on 2026-12-25 and
what is still left to do. The agent session that did the work ran in the **AgentBridge** plugin
(with a cloud model). The local model is used side by side with that, through a **different
plugin**: JetBrains AI Assistant (AI Chat), with OpenCode connected over ACP.

# Target Environment

* **Computer:** MacBook Pro (Apple M3 Pro), `arm64`
* **Memory:** 36 GB unified memory
* **Operating System:** macOS (Darwin 27.3)
* **IDE:** IntelliJ IDEA 2026.3.2
* **Local Model Runtime:** Ollama 0.40.25 (Homebrew)
* **Primary Model:** `qwen3:30b-a3b-instruct-2507-q4_K_M` (MoE: 30B total, 3B active; 18 GB on
  disk, 20 GB in memory with a 32,768-token context)
* **CLI Agent:** OpenCode 2.5.1 (Homebrew)
* **IDE plugin for the local model:** JetBrains AI Assistant (AI Chat, ACP agents)
* **Memory Limit:** Keep at least 12 GB of RAM free for macOS and IntelliJ IDEA.

The original plan used `qwen2.5-coder:14b`. That was changed to the Qwen3 model during Step 3.

# Rules

1. Do one step at a time.
2. Use Homebrew (`brew`) packages as much as possible for all installations. Use an alternative
   method only if no Homebrew package exists.
3. Do not delete existing files or settings.
4. Ask for my approval before you change a configuration file.
5. If a command fails, stop immediately. Show the exact error message.
6. Keep all explanations short and clear.

# Procedure and Results

## Step 1: Check the System (done)

| Check | Command | Result |
|---|---|---|
| CPU architecture | `uname -m` | `arm64` |
| Homebrew | `brew --version` | Homebrew 7.0.22 |
| Disk space | `df -h /` | 408 GB free (25 GB needed) |

## Step 2: Install and Start Ollama (done)

```sh
brew install ollama            # 0.40.25, with dependencies mlx 0.33.0 and mlx-c 0.8.0
brew services start ollama     # service label: sh.brew.ollama, starts at login
curl -s http://localhost:11434/api/tags   # → {"models":[]}
```

## Step 3: Download the Local Model (done)

1. A first `ollama pull qwen2.5-coder:14b` stopped at about 27% when the model was changed. Its
   partial blob (`~/.ollama/models/blobs/sha256-ac9bc7a69dab…-partial*`, 3.5 GB) was deleted with
   explicit approval.
2. The new model was downloaded in a terminal, because it takes about 30 minutes at 10 MB/s:

   ```sh
   ollama pull qwen3:30b-a3b-instruct-2507-q4_K_M
   ollama list   # qwen3:30b-a3b-instruct-2507-q4_K_M  19e422b02313  18 GB
   ```

3. A test prompt went through the API (`/api/generate`, prompt: "Write a Python function that
   checks if a number is prime. Code only."). The model answered with correct code.

   | Measurement | Value |
   |---|---|
   | Generation speed | 49.4 tokens/s |
   | Prompt processing | 65 tokens/s (short prompt) |
   | First load | 11.2 s (the model stays in memory for 5 minutes) |
   | `ollama ps` | 20 GB, 100% GPU, context 32768 |

   That leaves 16 GB for macOS and IntelliJ IDEA, so the 12 GB rule holds. The default context
   (32768) is large enough for an agent, so `OLLAMA_CONTEXT_LENGTH` was not changed.

## Step 4: Install a CLI Agent (done)

1. OpenCode, Goose and Qwen Code were not installed. OpenCode was chosen.
2. `brew search opencode` found the formula `opencode` (2.5.1).
3. `brew install opencode` downloads a 115 MB bottle. It ran in a terminal, because a 170-second
   command limit stopped the first try (the download shared bandwidth with the model pull).

   ```sh
   opencode --version   # opencode v2.5.1  (/opt/homebrew/bin/opencode)
   ```

## Step 5: Configure the CLI Agent (done, with approval)

New file `~/.config/opencode/opencode.json` (the folder was empty, nothing was overwritten):

```json
{
  "$schema": "https://opencode.ai/config.json",
  "provider": {
    "ollama": {
      "npm": "@ai-sdk/openai-compatible",
      "name": "Ollama (local)",
      "options": {
        "baseURL": "http://localhost:11434/v1",
        "apiKey": "ollama"
      },
      "models": {
        "qwen3:30b-a3b-instruct-2507-q4_K_M": {
          "name": "Qwen3 30B A3B Instruct (local)"
        }
      }
    }
  },
  "model": "ollama/qwen3:30b-a3b-instruct-2507-q4_K_M"
}
```

Check: `opencode models` lists `ollama/qwen3:30b-a3b-instruct-2507-q4_K_M`.

## Step 6: Connect OpenCode to IntelliJ IDEA with JetBrains AI Assistant (to do, manual)

AgentBridge stays as it is, for the cloud agent. The local model gets its own plugin: the AI
Chat of JetBrains AI Assistant, which runs ACP agents. ACP agents need no JetBrains AI
subscription. Both plugins can run in the same IDE window at the same time. Ollama serves the
model to OpenCode only, so the AgentBridge session is not affected.

1. Open **Settings > Plugins > Marketplace**, search for **JetBrains AI Assistant**, install it
   and restart IntelliJ IDEA (skip this if it is already installed and enabled).
2. Open the **AI Chat** tool window.
3. Add OpenCode. Choose one way:
   * **From the ACP registry:** **Settings > Tools > AI Assistant > Agents**, find **OpenCode**
     and install it. Check that it uses the Homebrew binary `/opt/homebrew/bin/opencode`.
   * **By hand:** in the AI Chat agent menu, choose **Add Custom Agent**. This creates and opens
     `~/.jetbrains/acp.json`. Ask for approval before changing it, and add:

     ```json
     {
       "agent_servers": {
         "OpenCode (local)": {
           "command": "/opt/homebrew/bin/opencode",
           "args": ["acp"],
           "use_idea_mcp": true,
           "use_custom_mcp": false
         }
       }
     }
     ```

     `use_idea_mcp: true` gives OpenCode the IDE's own MCP tools (project structure, files,
     search). If the agent does not appear, check that the JSON is valid and restart the IDE.
4. In AI Chat, choose **OpenCode (local)** as the agent and start a new chat. OpenCode reads the
   model from `~/.config/opencode/opencode.json`. Do not pick a model in AI Assistant.

Tip: when AI Assistant and AgentBridge are both open, give them their own tool window positions
(for example AgentBridge on the right, AI Chat at the bottom), so you can see which chat runs
locally.

## Step 7: Verify the Complete Setup (to do)

1. Open a small test project in IntelliJ IDEA, not a project with customer data.
2. In the AI Chat with **OpenCode (local)**, send one read-only command: *"List the files and
   folders in this project. Don't change anything."*
3. Confirm that the local model reads the project structure without errors.
4. Measure the speed while it runs: `ollama ps` (should show 100% GPU). For tokens per second,
   compare with Step 3 (49.4 tokens/s), or run
   `curl -s http://localhost:11434/api/generate -d '{"model":"qwen3:30b-a3b-instruct-2507-q4_K_M","prompt":"Say hi","stream":false}'`
   and divide `eval_count` by `eval_duration` (nanoseconds).

# Status

| Item | Status |
|---|---|
| Ollama service | Done: running, `brew services` starts it at login |
| Downloaded model | Done: `qwen3:30b-a3b-instruct-2507-q4_K_M`, 49.4 tokens/s on the GPU |
| CLI agent configuration | Done: OpenCode 2.5.1, `~/.config/opencode/opencode.json` |
| IDE connection (AI Assistant + ACP) | To do: Step 6 |
| End-to-end test | To do: Step 7 |
