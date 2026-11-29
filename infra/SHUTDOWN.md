# Checklist de desligamento (todo dia de nuvem, antes de dormir)

Regra: **subir → aquecer → executar → copiar resultados → desligar tudo → anotar as horas**.

1. Copiar os resultados e logs antes de derrubar:
   ```bash
   rsync -avz client-use1:~/sky_workdir/results/ results/
   for c in $(sky status -q | awk '{print $1}'); do
     rsync -avz "$c":~/gpu.csv "results/<cenario>/gpu_$c.csv" 2>/dev/null
     rsync -avz "$c":~/versions.txt "results/<cenario>/versions_$c.txt" 2>/dev/null
   done
   sky serve logs c4 --controller > results/C4/controller.log   # se o C4 rodou
   ```
2. Anotar as horas de cada VM em `results/usage.csv` (`resource_id,hours,extra_usd,note`), tirando de `sky status` / `sky cost-report`.
3. Derrubar:
   ```bash
   sky serve down -a -y
   sky down -a -y
   mgc virtual-machine instances list --region br-se1   # e delete de cada uma
   ```
4. Conferir que **nada** sobrou:
   - `sky status` e `sky serve status` vazios
   - AWS: EC2 → Instances em us-east-2 (única região permitida) (nenhuma *running*/*stopped*); EBS → Volumes soltos; Elastic IPs
   - GCP: Compute Engine → VM instances e Disks em us-east4, us-west1 e southamerica-east1
   - Magalu: console → Máquinas virtuais e volumes
5. Captura de tela dos consoles vazios no último dia (evidência para a apresentação).
