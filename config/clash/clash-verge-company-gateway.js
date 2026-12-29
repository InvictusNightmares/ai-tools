function main(config) {
  const LOCAL_PROXY_NAME = "company-gateway";
  const LOCAL_PROXY = {
    name: LOCAL_PROXY_NAME,
    type: "socks5",
    server: "127.0.0.1",
    port: 1080,
    udp: false,
    tfo: false
  };

  const LOCAL_RULES = [
    "DOMAIN,jumpserver.spicrhdk.com,DIRECT",
    "DOMAIN-SUFFIX,rhecube.com,company-gateway",
    "DOMAIN-SUFFIX,spicrhdk.com,company-gateway",
    "IP-CIDR,192.168.64.16/32,company-gateway,no-resolve",
    "IP-CIDR,10.18.246.233/32,company-gateway,no-resolve",
    "IP-CIDR,10.6.6.73/32,company-gateway,no-resolve",
    "IP-CIDR,106.14.0.208/32,PROXY,no-resolve"
  ];

  const SUPERSEDED_RULES = [
    "DOMAIN,xydt.spicrhdk.com,company-gateway",
    "DOMAIN,user-analysis.spicrhdk.com,company-gateway",
    "DOMAIN-SUFFIX,spicrhdk.com,DIRECT",
    "DOMAIN-SUFFIX,rhecube.com,DIRECT",
    "IP-CIDR,192.168.64.16/32,DIRECT,no-resolve",
    "IP-CIDR,10.18.246.233/32,DIRECT,no-resolve",
    "IP-CIDR,10.6.6.73/32,DIRECT,no-resolve",
    "IP-CIDR,106.14.0.208/32,PROXY,no-resolve"
  ];

  config = config || {};
  const proxies = Array.isArray(config.proxies) ? config.proxies : [];
  const rules = Array.isArray(config.rules) ? config.rules : [];

  config.proxies = [
    { ...LOCAL_PROXY },
    ...proxies.filter((proxy) => !proxy || proxy.name !== LOCAL_PROXY_NAME)
  ];

  config.rules = [
    ...LOCAL_RULES,
    ...rules.filter((rule) => !LOCAL_RULES.includes(rule) && !SUPERSEDED_RULES.includes(rule))
  ];

  return config;
}
