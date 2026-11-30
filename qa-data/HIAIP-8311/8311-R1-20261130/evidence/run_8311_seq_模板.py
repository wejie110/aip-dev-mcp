# 【模板】由 run_8311_seq.py 脱敏生成：
# 连接地址 / 账号 / 密码均为占位符（<MQ_HOST> 等），实际运行前改成本地真实值。
import json, subprocess, time, pymysql

URL = "http://192.168.14.7:9706/inner/data/receive/retail/plu"

base = {
    "pluId": "8311002", "pluCode": "TEST8312", "pluName": "称重码顺序测试",
    "pluAbbrName": "称重顺序测试", "barCode": "TEST8312001", "unit": "个",
    "spec": "测试规格", "clsCode": "01", "brandCode": "*", "pluModal": "0",
    "saleMode": "1", "dataStatus": "1", "qaDays": 0, "price": 0,
    "comUpdTime": "2026-11-27 17:00:00", "comUpdType": "1",
    "mngQaDaysType": "0", "needCreatePacket": "1", "udp8": "88880000",
}

def push(tag, serial, **override):
    body = dict(base)
    body["comSerialNo"] = serial
    body.update(override)
    for k, v in list(body.items()):
        if v is None:
            body.pop(k)
    p = "/home/wejie/.hermes/cache/scratch/_t.json"
    open(p, "w", encoding="utf-8").write(json.dumps([body], ensure_ascii=False))
    r = subprocess.run(["curl", "-s", "-m", "20", "-X", "POST", URL,
                        "-H", "Content-Type: application/json",
                        "--data-binary", "@" + p], capture_output=True, text=True)
    print("[%s] push resp: %s" % (tag, r.stdout.strip()[:120]))
    time.sleep(6)
    show(tag)

def conn():
    return pymysql.connect(host="<DB_HOST>", port=3306, user="<DB_USER>",
                           password="****", charset="utf8mb4")

def show(tag):
    c = conn(); cur = c.cursor()
    cur.execute("select weigh_code, udp8, data_status from aip4_odm.plu_info where plu_code='TEST8312'")
    odm = cur.fetchall()
    cur.execute("select weigh_code, udp8, data_status from aip4_sale.plu_info where plu_code='TEST8312'")
    sale = cur.fetchall()
    cur.execute("select WeightCode, DATASTATUS from aip4_sale.vctl_posplu where PLUCODE='TEST8312'")
    vctl = cur.fetchall()
    c.close()
    print("   [%s] odm=%s sale=%s vctl=%s" % (tag, odm, sale, vctl))

push("T7-weighCode=C1", 8311002, weighCode="C1-CODE")
push("T8-weighCode=C2", 8311003, weighCode="C2-CODE")
push("T9-不带weighCode", 8311004)
push("T10-删除", 8311005, dataStatus="2")
