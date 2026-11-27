# 拉丁语系 OCR 模型

文件：latin_PP-OCRv3_rec_mobile.onnx，8,978,191 字节。

用于「其他外文」的本地扫描识别，补足默认中文识别字表中缺少的法德语重音、变音字符；不改变中文和英文模式的模型。不调用在线服务。

来源：[RapidAI / RapidOCR 官方模型清单](https://github.com/RapidAI/RapidOCR/blob/main/python/rapidocr/default_models.yaml)，基于 PaddleOCR 模型。

下载地址：https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.9.2/onnx/PP-OCRv4/rec/latin_PP-OCRv3_rec_mobile.onnx

SHA256：e9d7a33667e8aaa702862975186adf2012e3f390cc0f9422865957125f8071cf

运行前校验该哈希，不在运行时自动下载或更新。其他文字体系的扫描识别仍取决于所配 OCR 模型；有文字层的文档使用原有 Unicode 文字提取。
