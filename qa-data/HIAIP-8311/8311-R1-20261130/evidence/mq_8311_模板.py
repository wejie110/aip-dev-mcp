# 【模板】由 mq_8311.py 脱敏生成：
# 连接地址 / 账号 / 密码均为占位符（<MQ_HOST> 等），实际运行前改成本地真实值。
import json, time, pika, pymysql

HOST, PORT, USER, PWD, VH = "<MQ_HOST>", 5672, "<MQ_USER>", "****", "/"
QUEUE = "sale-initial-main-data-collect-queue"

def send(tag, plu_id, plu_code, weigh_code, udp8, serial):
    ent = {
        "pluId": plu_id, "pluCode": plu_code, "pluName": "回落测试商品",
        "pluAbbrName": "回落测试", "barCode": plu_code + "001",
        "dataStatus": "1", "clsCode": "01", "pluModal": "0", "oriPluModal": "01", "saleMode": "1",
        "qaDays": 0, "recTime": "2026-11-27 17:00:00",
        "udp8": udp8, "pluImageList": [],
    }
    if weigh_code is not None:
        ent["weighCode"] = weigh_code
    msg = {
        "dataType": "ITEM_PLU", "dataKey": plu_id,
        "body": json.dumps(ent, ensure_ascii=False),
        "serviceMes": "all", "oprType": "1",
        "clientUpdSerialNo": serial, "clientUpdTime": "2026-11-27 17:00:00",
    }
    params = pika.ConnectionParameters(host=HOST, port=PORT, virtual_host=VH,
        credentials=pika.PlainCredentials(USER, PWD), socket_timeout=15)
    conn = pika.BlockingConnection(params); ch = conn.channel()
    ch.basic_publish(exchange="", routing_key=QUEUE,
        body=json.dumps(msg, ensure_ascii=False).encode("utf-8"),
        properties=pika.BasicProperties(content_type="application/json", delivery_mode=2))
    conn.close()
    print("[%s] sent" % tag)
    time.sleep(6)
    c = pymysql.connect(host="<DB_HOST>", port=3306, user="<DB_USER>",
                        password="****", charset="utf8mb4")
    cur = c.cursor()
    cur.execute("select plu_code, udp8, weigh_code from aip4_sale.plu_info where plu_code=%s", (plu_code,))
    sale = cur.fetchall()
    cur.execute("select PLUCODE, WeightCode from aip4_sale.vctl_posplu where PLUCODE=%s", (plu_code,))
    vctl = cur.fetchall()
    cur.execute("select count(*) from aip4_odm.plu_info where plu_code=%s", (plu_code,))
    odm = cur.fetchone()
    c.close()
    print("   [%s] odm_count=%s sale=%s vctl=%s" % (tag, odm, sale, vctl))

# T11: 报文无 weighCode，udp8 有值 -> 期望接口表回落 udp8
send("T11-回落udp8", "8311005", "TEST8315", None, "77777777", 8311010)
# T12: 报文 weighCode 有值 + udp8 有值 -> 期望优先 weighCode
send("T12-优先weighCode", "8311006", "TEST8316", "W-PRIORITY", "88888888", 8311011)
