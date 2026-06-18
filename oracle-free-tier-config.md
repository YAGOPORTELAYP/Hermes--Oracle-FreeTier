# Oracle Cloud Free Tier — Configuração

## Conta
- Email: yago7portela@gmail.com
- Tenancy OCID: ocid1.tenancy.oc1..aaaaaaaadnv5sfw7o6or3evpaevo2lvsanq6t63qiz7tg3weemdjnw2r2p7q
- Região: us-ashburn-1
- Tipo: Free Tier (Always Free)

## OCI CLI (Mac)
```ini
[DEFAULT]
user=ocid1.user.oc1..aaaaaaaaitz4alx5xrr4zinepgzekuiml3pcrph7qb25ymqvo2hvk74dwefq
fingerprint=d6:0a:61:36:65:38:d6:39:c3:76:40:e2:a0:9f:c8:07
tenancy=ocid1.tenancy.oc1..aaaaaaaadnv5sfw7o6or3evpaevo2lvsanq6t63qiz7tg3weemdjnw2r2p7q
region=us-ashburn-1
key_file=~/.oci/oci_api_key.pem
```

## Budget & Alertas
- Budget de US$1 configurado no compartment root
- Alerta de e-mail em 100% (yago7portela@gmail.com)
- Budget OCID: ocid1.budget.oc1.iad.amaaaaaauo46zsiaw3mgnfk6oazjfhwgen7f4xvhk3agmzcy6cqr6gm7cpsa

## VM Planejada
- Shape: VM.Standard.A1.Flex (Ampere ARM64)
- CPU: 2 OCPU
- RAM: 12 GB
- Boot: 200 GB
- SO: Ubuntu 24.04 ARM64
- Finalidade: Hermes Agent + 9Router + n8n + Hermes WebUI + Tailscale + Punk Records

## Stack a migrar (ex-Kamatera)
- Hermes Agent com gateway Telegram
- 9Router (roteador de AI)
- n8n (automações)
- Hermes WebUI
- Tailscale Serve
- Punk Records MCP (shared brain)

## Observações
- Upgrade pra PAYG pendente (necessário pra evitar reclaim de idle instances)
- Jun/2026: Oracle reduziu limite A1 de 4/24 pra 2/12 OCPU/RAM
