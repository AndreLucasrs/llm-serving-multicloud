#!/usr/bin/env bash
# 'sky logs --no-follow' trava com o vLLM rodando. Mata depois de 45 s e confere o orçamento direto no log da réplica.
D=$(cd "$(dirname "$0")" && pwd)
while pgrep -f c01aws/retry.sh >/dev/null; do
  for p in $(pgrep -f "sky logs r-c01 --no-follow"); do
    e=$(ps -o etime= -p $p | tr -d ' '); s=$(echo "$e" | awk -F: '{if(NF==3)print $1*3600+$2*60+$3; else print $1*60+$2}')
    if [ "${s:-0}" -gt 45 ]; then kill $p
      b=$(timeout 30 ssh r-c01 'f=$(ls -td ~/sky_logs/*/ | head -1); echo "$(basename $f) $(grep -rhoE "max_num_batched_tokens=[0-9]+" $f | head -1)"' 2>/dev/null)
      echo "$(date '+%d/%m %H:%M') $b" >> $D/budget-check.txt; fi
  done; sleep 20
done
