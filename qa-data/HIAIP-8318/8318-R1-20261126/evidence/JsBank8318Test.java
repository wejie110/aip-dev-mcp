import com.histone.cloud.sale.common.model.AppRequestPluModelV2;
import com.histone.cloud.sale.common.model.jsbank.JsBankGoodsBuilder;
import com.histone.cloud.sale.common.model.jsbank.JsBankParamsBuilder;
import com.histone.cloud.sale.common.model.pay.PayAppRequestModel;
import com.histone.cloud.sale.common.model.pay.PayQueryAppRequestModel;
import com.histone.cloud.sale.entity.PosPayMsgEntity;
import com.histone.cloud.sale.repositories.PromotionRepository;

import javax.crypto.Cipher;
import javax.crypto.spec.SecretKeySpec;
import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.lang.reflect.Field;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLDecoder;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Base64;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;

/**
 * HIAIP-8318 建行渠道真实报文模拟测试
 * 用 109901/款机10 的真实 pos_pay_msg 配置 + 真实建行参数 + 真实商品明细，
 * 走 JsBankParamsBuilder/JsBankGoodsBuilder 生成真实 PAY100 请求，并对 ccbParam 做解密回环与签名校验。
 */
public class JsBank8318Test {

    // 建行联调参数（桌面 建行支付联调与测试参数.txt，MCH_ID=105000154118026 与本门店一致）
    private static final String CCB_URL = "https://ibsbjstar.ccb.com.cn/CCBIS/B2CMainPlat_00_BEPAY";
    private static final String BRANCH_ID = "340000000";
    private static final String PUBLIC_KEY = "30819c300d06092a864886f70d010101050003818a003081860281804e75afd24ff87f1a574d02d1eedc22bb381f43f24e12fac3207d2a67e836f04e0c4d8915fcbd5bd1abed563bc7d2ddfec98f61796c90034982c09b20ee988f73e9a1a0420dd20fbc4863977dabc1fd29b9b373e6d279dc859a48c0f6449e9b14298735f9d01d945e7e4acfbfa87691c9f26c8453ce743b22318f95a4d745633b0201112369922d90ab71ef4bb13bb3020111";
    private static final String MD5_SALT = "20120315201809041004";

    // 真实 pos_pay_msg（aip4_sale，shop_code=109901 pos_no=10 channel_code=jsBank）
    private static PosPayMsgEntity payMsg(String terminalId) {
        PosPayMsgEntity e = new PosPayMsgEntity();
        e.setShopCode("109901");
        e.setPosNo("10");
        e.setChannelCode("jsBank");
        e.setMerchantNo("105000154118026");
        e.setTerminalId(terminalId);
        e.setRemark(PUBLIC_KEY);
        return e;
    }

    private static AppRequestPluModelV2 plu(String code, String name, String price, String qty) {
        AppRequestPluModelV2 p = new AppRequestPluModelV2();
        p.setPluCode(code);
        p.setPluName(name);
        p.setPrice(price);
        p.setQuantity(qty);
        p.setBarCode("6922848668409");
        return p;
    }

    /** 真实 sale.pay 报文（商品取自 promotion_detail 生效活动 proid=12） */
    private static PayAppRequestModel payReq(String payMethod) {
        PayAppRequestModel r = new PayAppRequestModel();
        r.setOrgCode("109901");
        r.setPosNo("10");
        r.setPayCode("JSBANK");
        r.setPayMethod(payMethod);
        r.setAuthCode("134737690209713402");
        r.setOutTradeNo("JSB" + System.currentTimeMillis());
        r.setTotal("12.50");
        r.setSubject("吉麦隆测试门店");
        r.setSaleNo("20261126160001");
        r.setSaleTime("2026-11-26 16:00:00");
        List<AppRequestPluModelV2> list = new ArrayList<>();
        list.add(plu("2024815", "家乐减油凉拌汁调味料（椒麻）", "8.88", "2"));
        list.add(plu("2024816", "家乐0脂凉拌汁调味料（鲜爽）", "3.62", "1"));
        list.add(plu("9999999", "不在活动范围内的商品", "5.00", "1"));
        r.setPlu(list);
        return r;
    }

    private static JsBankParamsBuilder builder() throws Exception {
        JsBankParamsBuilder b = new JsBankParamsBuilder();
        set(b, "ccbUrl", CCB_URL);
        set(b, "branchId", BRANCH_ID);
        set(b, "merchantFlag", "1");
        set(b, "enablePluType", "1");

        JsBankGoodsBuilder goodsBuilder = new JsBankGoodsBuilder();
        set(goodsBuilder, "promotionRepository", new PromotionRepository() {
            @Override
            public Set<String> queryActiveScopePluCodes(String date) {
                return new HashSet<>(Arrays.asList("2024815", "2024816", "2024817", "2025050"));
            }
        });
        set(b, "jsBankGoodsBuilder", goodsBuilder);
        return b;
    }

    private static void set(Object target, String fieldName, Object value) throws Exception {
        Field f = target.getClass().getDeclaredField(fieldName);
        f.setAccessible(true);
        f.set(target, value);
    }

    public static void main(String[] args) throws Exception {
        JsBankParamsBuilder b = builder();

        System.out.println("========== 1. PAY100 微信（merchant-flag=1, terminal_id=" + "037639969）==========");
        PayAppRequestModel wxReq = payReq("$wx");
        String wxUrl = b.payReqBuild(wxReq, payMsg("037639969"));
        System.out.println("URL: " + wxUrl);
        dump("微信", wxUrl);

        System.out.println("\n========== 2. PAY100 支付宝 ==========");
        String zfbUrl = b.payReqBuild(payReq("$zfb"), payMsg("037639969"));
        dump("支付宝", zfbUrl);

        System.out.println("\n========== 3. PAY101 查询 ==========");
        PayQueryAppRequestModel q = new PayQueryAppRequestModel();
        q.setOrgCode("109901");
        q.setPosNo("10");
        q.setPayCode("JSBANK");
        q.setPayMethod("$wx");
        q.setOutTradeNo("JSB20261126160001");
        String qUrl = b.payQueryReqBuild(q, payMsg("037639969"), 1);
        System.out.println("URL: " + qUrl);
        dump("查询", qUrl);

        System.out.println("\n========== 4. merchant-flag=2 三段终端（回归：一期行为）==========");
        set(b, "merchantFlag", "2");
        set(b, "enablePluType", "0");
        String offUrl = b.payReqBuild(payReq("$wx"), payMsg("037639969#1050001541180260011#10745351"));
        dump("线下三段", offUrl);

        System.out.println("\n========== 5. 特殊字符 & 超长截断（30 条）==========");
        final List<AppRequestPluModelV2> many = new ArrayList<>();
        for (int i = 0; i < 30; i++) {
            many.add(plu(String.format("%07d", 1000000 + i), "家乐#凉拌汁&500ml\"大瓶装\"", "1.00", "1"));
        }
        JsBankGoodsBuilder gb = new JsBankGoodsBuilder();
        set(gb, "promotionRepository", new PromotionRepository() {
            @Override
            public Set<String> queryActiveScopePluCodes(String date) {
                Set<String> s = new HashSet<>();
                for (AppRequestPluModelV2 p : many) {
                    s.add(p.getPluCode());
                }
                return s;
            }
        });
        String manyJson = gb.build("$wx", many);
        System.out.println("30 条商品输出长度: " + (manyJson == null ? "null" : manyJson.length()));
        System.out.println("首条商品节点: " + (manyJson == null ? "null" : manyJson.substring(0, Math.min(170, manyJson.length()))));
        int goodsCnt = manyJson == null ? 0 : manyJson.split("\"goods_id\"").length - 1;
        System.out.println("实际保留商品数: " + goodsCnt + " / 30（JSON 上限 2000 字符）");

        System.out.println("\n========== 6. 真实 HTTP POST 建行网关 ==========");
        try {
            URL url = new URL(wxUrl);
            HttpURLConnection conn = (HttpURLConnection) url.openConnection();
            conn.setRequestMethod("POST");
            conn.setConnectTimeout(10000);
            conn.setReadTimeout(15000);
            conn.setDoOutput(true);
            conn.setDoInput(true);
            conn.connect();
            int code = conn.getResponseCode();
            InputStream is = code >= 400 ? conn.getErrorStream() : conn.getInputStream();
            StringBuilder sb = new StringBuilder();
            if (is != null) {
                BufferedReader br = new BufferedReader(new InputStreamReader(is, "UTF-8"));
                String line;
                while ((line = br.readLine()) != null) {
                    sb.append(line);
                }
                br.close();
            }
            System.out.println("HTTP " + code + " 返回: " + sb);
            conn.disconnect();
        } catch (Exception e) {
            System.out.println("建行网关请求异常（预期，内网环境不通）: " + e.getClass().getName() + ": " + e.getMessage());
        }
    }

    /** 打印解密后的参数串并校验 MD5 签名 */
    private static void dump(String tag, String fullUrl) throws Exception {
        int idx = fullUrl.indexOf("ccbParam=");
        String ccbParam = fullUrl.substring(idx + "ccbParam=".length());
        String plain = decrypt(ccbParam);
        System.out.println("[" + tag + "] 解密参数串: " + plain);
        String[] parts = plain.split("&");
        Map<String, String> map = new TreeMap<>();
        String sign = null;
        for (String kv : parts) {
            int p = kv.indexOf('=');
            String k = kv.substring(0, p);
            String v = kv.substring(p + 1);
            if ("SIGN".equals(k)) {
                sign = v;
            } else {
                map.put(k, v);
            }
        }
        StringBuilder sorted = new StringBuilder();
        for (Map.Entry<String, String> e : map.entrySet()) {
            if (sorted.length() > 0) {
                sorted.append("&");
            }
            sorted.append(e.getKey()).append("=").append(e.getValue());
        }
        String calc = md5(sorted.toString() + MD5_SALT);
        System.out.println("[" + tag + "] SIGN 校验: " + (calc.equals(sign) ? "通过" : "不通过 calc=" + calc + " sign=" + sign));
        System.out.println("[" + tag + "] TERMNO1 是否存在: " + map.containsKey("TERMNO1")
                + " ; TERMNO2 是否存在: " + map.containsKey("TERMNO2"));
    }

    private static String decrypt(String ccbParam) throws Exception {
        String base64 = URLDecoder.decode(ccbParam, "ISO-8859-1").replace(",", "+");
        byte[] data = Base64.getDecoder().decode(base64);
        String key = PUBLIC_KEY.length() >= 30 ? PUBLIC_KEY.substring(PUBLIC_KEY.length() - 30) : PUBLIC_KEY;
        key = key.substring(0, 8);
        Cipher cipher = Cipher.getInstance("DES/ECB/PKCS5Padding");
        cipher.init(Cipher.DECRYPT_MODE, new SecretKeySpec(key.getBytes(), "DES"));
        return new String(cipher.doFinal(data), "UTF-16");
    }

    private static String md5(String s) throws Exception {
        MessageDigest md = MessageDigest.getInstance("MD5");
        byte[] d = md.digest(s.getBytes("UTF-8"));
        StringBuilder sb = new StringBuilder();
        for (byte x : d) {
            sb.append(String.format("%02x", x & 0xff));
        }
        return sb.toString();
    }
}
