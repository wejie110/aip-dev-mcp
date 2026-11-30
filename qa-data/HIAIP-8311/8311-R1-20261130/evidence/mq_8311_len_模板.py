# 【模板】由 mq_8311_len.py 脱敏生成：
# 连接地址 / 账号 / 密码均为占位符（<MQ_HOST> 等），实际运行前改成本地真实值。
import json, time, pika, pymysql

HOST, PORT, USER, PWD, VH = "<MQ_HOST>", 5672, "<MQ_USER>", "****", "/"
QUEUE = "sale-initial-main-data-collect-queue"

def send(tag, plu_id, plu_code, weigh_code, serial):
    ent = {
        "pluId": plu_id, "pluCode": plu_code, "pluName": "长度边界测试",
        "pluAbbrName": "长度测试", "barCode": plu_code + "001",
        "dataStatus": "1", "clsCode": "01", "pluModal": "0", "oriPluModal": "01",
        "saleMode": "1", "qaDays": 0, "recTime": "2026-11-27 17:00:00",
        "udp8": "55555555", "pluImageList": [],
        "weighCode": weigh_code,
    }
    msg = {"dataType": "ITEM_PLU", "dataKey": plu_id,
           "body": json.dumps(ent, ensure_ascii=False),
           "serviceMes": "all", "oprType": "1",
           "clientUpdSerialNo": serial, "clientUpdTime": "2026-11-27 17:00:00"}
    p = pika.ConnectionParameters(host=HOST, port=PORT, virtual_host=VH,
        credentials=pika.PlainCredentials(USER, PWD), socket_timeout=15)
    conn = pika.BlockingConnection(p); ch = conn.channel()
    ch.basic_publish(exchange="", routing_key=QUEUE,
        body=json.dumps(msg, ensure_ascii=False).encode("utf-8"),
        properties=pika.BasicProperties(content_type="application/json", delivery_mode=2))
    conn.close()
    time.sleep(6)
    c = pymysql.connect(host="<DB_HOST>", port=3306, user="<DB_USER>",
                        password="****", charset="utf8mb4")
    cur = c.cursor()
    cur.execute("select plu_code, char_length(weigh_code), weigh_code from aip4_sale.plu_info where plu_code=%s", (plu_code,))
    sale = cur.fetchall()
    cur.execute("select PLUCODE, char_length(WeightCode) from aip4_sale.vctl_posplu where PLUCODE=%s", (plu_code,))
    vctl = cur.fetchall()
    cur.execute("select count(*), max(try_times), left(max(error_msg),60) from aip4_odm.main_data_publish_record where data_key=%s", (plu_id,))
    err = cur.fetchone()
    c.close()
    print("[%s] len=%d sale=%s vctl=%s err_record=%s" % (tag, len(weigh_code), sale, vctl, err))

send("T13-50位", "8311007", "TEST8317", "A" * 50, 8311020)
send("T14-51位", "8311008", "TEST8318", "B" * 51, 8311021)
