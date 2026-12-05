#!/usr/bin/env python3
"""Guardrail de gasto AWS do Tema 7: o gasto do mês NUNCA pode passar de US$50.

Estimativa (conservadora, pega o maior valor):
  - Cost Explorer, mês corrente (SOMADO ao registro local, de propósito) (atrasa algumas horas; cache de 30 min porque cada chamada custa US$0,01);
  - registro local de cada instância vista ligada: (última vez vista - lançamento) x preço/h;
  - mais o custo acumulado das instâncias ligadas agora.
Sem credencial ou sem leitura = gasto DESCONHECIDO = trata como bloqueado.

Uso:
  aws_gasto.py              imprime o resumo (exit 0 ok, 1 alerta, 2 bloqueado/desconhecido)
  aws_gasto.py --check      igual, para scripts: exit != 0 => não lançar nada na AWS
  aws_gasto.py --hook-prompt   hook UserPromptSubmit: injeta lembrete no contexto
  aws_gasto.py --hook-bash     hook PreToolUse(Bash): nega lançamento se bloqueado
"""
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time

CAP = 50.0        # teto absoluto definido pelo André
BLOCK_AT = 42.0   # não lança nada novo daqui para cima (margem de ~1 cenário, ~US$8)
WARN_AT = 35.0
PROFILE = os.environ.get("T7_AWS_PROFILE", "llm-serving-multicloud")
REGIONS = ["us-east-2", "us-east-1"]  # us-east-1 é negada por SCP: sem permissão lá = nada ligado lá
PRICE = {"g6.xlarge": 0.805, "g6.2xlarge": 0.978, "m6i.xlarge": 0.192, "m6i.large": 0.096,
         "t3.micro": 0.0104, "t3.small": 0.0208, "t3.medium": 0.0416}
DEFAULT_PRICE = 1.0  # tipo desconhecido: assume caro
STATE = os.path.expanduser("~/.cache/t7-aws-gasto.json")
CE_TTL = 1800


def aws(*args, timeout=25):
    env = dict(os.environ, AWS_PROFILE=PROFILE, AWS_PAGER="")
    r = subprocess.run(["aws", *args, "--output", "json"], capture_output=True, text=True,
                       timeout=timeout, env=env)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip().splitlines()[-1][:200])
    return json.loads(r.stdout or "{}")


def load():
    try:
        with open(STATE) as f:
            return json.load(f)
    except Exception:
        return {}


def save(s):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    with open(STATE, "w") as f:
        json.dump(s, f, indent=1)


def measure():
    now = dt.datetime.now(dt.timezone.utc)
    month = now.strftime("%Y-%m")
    s = load()
    if s.get("month") != month:
        s = {"month": month, "instances": {}}
    errors = []

    # instâncias ligadas agora
    running = []
    for reg in REGIONS:
        try:
            d = aws("ec2", "describe-instances", "--region", reg, "--filters",
                    "Name=instance-state-name,Values=pending,running,stopping,shutting-down")
            for r in d.get("Reservations", []):
                for i in r.get("Instances", []):
                    lt = dt.datetime.fromisoformat(i["LaunchTime"].replace("Z", "+00:00"))
                    rec = s["instances"].setdefault(i["InstanceId"], {
                        "type": i["InstanceType"], "region": reg, "launch": lt.isoformat()})
                    rec["last_seen"] = now.isoformat()
                    running.append((i["InstanceId"], i["InstanceType"], reg, lt))
        except Exception as e:
            if reg != "us-east-2" and "UnauthorizedOperation" in str(e):
                continue  # região barrada pela política da conta: não há como lançar nela
            errors.append(f"ec2 {reg}: {e}")

    local = 0.0
    for rec in s["instances"].values():
        h = (dt.datetime.fromisoformat(rec["last_seen"]) - dt.datetime.fromisoformat(rec["launch"])).total_seconds() / 3600
        local += max(h, 0) * PRICE.get(rec["type"], DEFAULT_PRICE)
    run_rate = sum(PRICE.get(t, DEFAULT_PRICE) for _, t, _, _ in running)

    # Cost Explorer (cache)
    ce = s.get("ce")
    if not ce or time.time() - ce.get("at", 0) > CE_TTL:
        try:
            start = now.strftime("%Y-%m-01")
            end = (now + dt.timedelta(days=1)).strftime("%Y-%m-%d")
            d = aws("ce", "get-cost-and-usage", "--region", "us-east-1", "--time-period",
                    f"Start={start},End={end}", "--granularity", "MONTHLY", "--metrics", "UnblendedCost", "--filter",
                    '{"Not":{"Dimensions":{"Key":"RECORD_TYPE","Values":["Credit","Refund"]}}}')  # gasto antes de créditos
            amt = sum(float(x["Total"]["UnblendedCost"]["Amount"]) for x in d.get("ResultsByTime", []))
            ce = {"at": time.time(), "usd": amt}
            s["ce"] = ce
        except Exception as e:
            errors.append(f"cost explorer: {e}")
    save(s)

    ce_usd = ce["usd"] if ce else None
    # CE já inclui parte do que está ligado; somar o acumulado das ligadas é conservador de propósito
    accrued_now = sum((now - lt).total_seconds() / 3600 * PRICE.get(t, DEFAULT_PRICE) for _, t, _, lt in running)
    # soma (não máximo): o Cost Explorer atrasa horas e o registro local só vê o que o script viu ligado;
    # somar conta duas vezes as horas que o CE já registrou, mas erra sempre para cima e nunca diminui.
    est = (ce_usd or 0.0) + local
    unknown = bool(errors) and (ce_usd is None or any(e.startswith("ec2") for e in errors))
    return {"est": est, "ce": ce_usd, "ce_age_min": (time.time() - ce["at"]) / 60 if ce else None,
            "local": local, "running": running, "rate": run_rate, "errors": errors, "unknown": unknown}


def level(m):
    if m["unknown"] or m["est"] >= BLOCK_AT:
        return 2
    return 1 if m["est"] >= WARN_AT else 0


def summary(m):
    lv = level(m)
    tag = ["OK", "ALERTA", "BLOQUEADO"][lv]
    if m["unknown"]:
        tag = "BLOQUEADO (gasto desconhecido)"
    lines = [f"[guardrail AWS Tema 7] {tag}: estimativa US${m['est']:.2f} de US${CAP:.0f} "
             f"(teto absoluto; nada novo acima de US${BLOCK_AT:.0f})."]
    ce = "sem leitura" if m["ce"] is None else f"US${m['ce']:.2f} (há {m['ce_age_min']:.0f} min, atrasa horas)"
    lines.append(f"Cost Explorer: {ce}; registro local de instâncias: US${m['local']:.2f}.")
    if m["running"]:
        lst = ", ".join(f"{t}@{r}" for _, t, r, _ in m["running"])
        left = max(CAP - m["est"], 0) / m["rate"] if m["rate"] else 0
        lines.append(f"Ligadas agora: {lst} (~US${m['rate']:.2f}/h; ~{left:.1f} h até US${CAP:.0f}).")
    else:
        lines.append("Nenhuma instância AWS ligada.")
    if m["errors"]:
        lines.append("Erros: " + "; ".join(m["errors"]) + " (refazer `aws login --profile llm-serving-multicloud`).")
    return lv, "\n".join(lines)


LAUNCH = re.compile(r"\bsky\s+(launch|start|serve\s+up|serve\s+update|jobs\s+launch)\b|"
                    r"\bec2\s+run-instances\b|\bec2\s+start-instances\b|"
                    r"(run|retry)[\w-]*\.sh\b")


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode == "--hook-bash":
        try:
            cmd = json.load(sys.stdin).get("tool_input", {}).get("command", "")
        except Exception:
            cmd = ""
        if not LAUNCH.search(cmd):
            return 0
        # lançamento explicitamente só no GCP passa sem consultar a AWS
        if re.search(r"--infra\s+gcp|--cloud\s+gcp", cmd) and "aws" not in cmd:
            return 0
        m = measure()
        lv, txt = summary(m)
        if lv == 2:
            print(json.dumps({"hookSpecificOutput": {
                "hookEventName": "PreToolUse", "permissionDecision": "deny",
                "permissionDecisionReason": txt + "\nLançamento negado pelo guardrail de US$50."}}))
        else:
            print(json.dumps({"hookSpecificOutput": {
                "hookEventName": "PreToolUse", "additionalContext": txt}}))
        return 0
    m = measure()
    lv, txt = summary(m)
    if mode == "--hook-prompt":
        rule = ("\nREGRA DO ANDRÉ: o gasto AWS não pode passar de US$50 no total. Confira este número antes "
                "de lançar ou manter qualquer coisa na AWS, derrube as VMs ao fim de cada cenário e avise "
                "o André se a estimativa passar de US$35.")
        print(json.dumps({"systemMessage": txt.splitlines()[0],
                          "hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                                 "additionalContext": txt + rule}}))
        return 0
    print(txt)
    return lv


if __name__ == "__main__":
    sys.exit(main())
