from flask import Flask, request, jsonify
import requests
import json

app = Flask(__name__)

# ==================== 你的配置 ====================
# 1. 飞书自建应用的 App ID 和 Secret
#    去飞书开发者平台 https://open.feishu.cn/app 创建企业自建应用，获取以下信息
FEISHU_APP_ID = "cli_xxxxxxxxxxxxxxxx"
FEISHU_APP_SECRET = "xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"

# 2. 多维表格的 app_token 和 table_id
#    打开你的多维表格，URL 里有 https://xxx.feishu.cn/base/xxxxxxxxx?table=xxxxxx
BASE_TOKEN = "你的base_token"
TABLE_ID = "你的table_id"

# 3. Kimi API Key
#    去 https://platform.moonshot.cn/console/api-keys 获取
KIMI_API_KEY = "sk-xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"

# 4. 你的筛选 Prompt（按你需求改）
SYSTEM_PROMPT = """
你是一位资深HR招聘专家。请根据候选人简历内容，判断是否值得约面试。
判断标准：
1. 有3年以上相关经验 → 通过
2. 经验不足但潜力明显（名校/大厂/优秀项目）→ 待定  
3. 完全不匹配或经验太浅 → 不通过

必须只返回如下JSON格式，不要有任何其他文字：
{
  "result": "通过/待定/不通过",
  "reason": "一句话评价，说明判断依据"
}
"""
# =================================================

def get_feishu_token():
    """获取飞书 tenant_access_token"""
    resp = requests.post(
        "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
        json={"app_id": FEISHU_APP_ID, "app_secret": FEISHU_APP_SECRET}
    )
    return resp.json()["tenant_access_token"]

def download_file(file_url, tenant_token):
    """从飞书下载PDF/图片到本地"""
    headers = {"Authorization": f"Bearer {tenant_token}"}
    resp = requests.get(file_url, headers=headers)
    if resp.status_code != 200:
        raise Exception(f"下载附件失败: {resp.status_code}")
    return resp.content

def upload_to_kimi(file_bytes, filename):
    """上传文件到Kimi Files API，获取file_id"""
    files = {
        "file": (filename, file_bytes, "application/pdf")
    }
    headers = {"Authorization": f"Bearer {KIMI_API_KEY}"}
    resp = requests.post(
        "https://api.moonshot.cn/v1/files",
        headers=headers,
        files=files
    )
    result = resp.json()
    if "id" not in result:
        raise Exception(f"Kimi上传失败: {result}")
    return result["id"]

def kimi_screen(file_id):
    """调用Kimi分析简历"""
    headers = {"Authorization": f"Bearer {KIMI_API_KEY}"}
    
    # Step 1: 创建会话
    chat_resp = requests.post(
        "https://api.moonshot.cn/v1/chat/completions",
        headers={**headers, "Content-Type": "application/json"},
        json={
            "model": "kimi-k2-0711",
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": [
                        {"type": "file", "file_url": {"url": file_id}},
                        {"type": "text", "text": "请判断这份简历"}
                    ]
                }
            ],
            "response_format": {"type": "json_object"}
        }
    )
    
    result = chat_resp.json()
    content = result["choices"][0]["message"]["content"]
    
    # 解析JSON（Kimi会返回字符串形式的JSON）
    try:
        parsed = json.loads(content)
        return parsed.get("result", "待定"), parsed.get("reason", "无评价")
    except:
        # 如果解析失败，按文本提取第一行作为结果
        lines = content.strip().split("\n")
        return lines[0] if lines else "待定", content

def update_feishu_record(record_id, result, reason, token):
    """把结果回写到飞书多维表格"""
    url = f"https://open.feishu.cn/open-apis/bitable/v1/apps/{BASE_TOKEN}/tables/{TABLE_ID}/records/{record_id}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json"
    }
    payload = {
        "fields": {
            "是否约面": result,      # 注意：这里的字段名必须和你表格里的完全一致
            "未通过原因": reason     # 如果没有这个字段，可以删掉或改名
        }
    }
    resp = requests.put(url, headers=headers, json=payload)
    return resp.json()

@app.route("/screen", methods=["POST"])
def screen():
    try:
        data = request.get_json()
        record_id = data.get("record_id")
        resume_info = data.get("resume_file")  # 飞书附件字段是一个对象/数组
        
        if not record_id or not resume_info:
            return jsonify({"error": "缺少参数"}), 400
        
        # 飞书附件字段结构通常是个数组，取第一个
        if isinstance(resume_info, list):
            resume_info = resume_info[0]
        
        file_url = resume_info.get("url") or resume_info.get("tmp_url")
        file_name = resume_info.get("name", "resume.pdf")
        
        print(f"收到简历: {file_name}, record_id: {record_id}")
        
        # 1. 获取飞书token
        token = get_feishu_token()
        
        # 2. 下载PDF
        file_bytes = download_file(file_url, token)
        print(f"下载完成, 大小: {len(file_bytes)} bytes")
        
        # 3. 上传到Kimi
        file_id = upload_to_kimi(file_bytes, file_name)
        print(f"Kimi file_id: {file_id}")
        
        # 4. Kimi分析
        result, reason = kimi_screen(file_id)
        print(f"判断结果: {result}, 原因: {reason}")
        
        # 5. 回写飞书
        update_feishu_record(record_id, result, reason, token)
        
        return jsonify({"status": "ok", "result": result, "reason": reason})
    
    except Exception as e:
        print(f"错误: {str(e)}")
        return jsonify({"error": str(e)}), 500

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)