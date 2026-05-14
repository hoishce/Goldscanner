from main import load_config, get_bank_gold_price

cfg = load_config()
result = get_bank_gold_price(cfg)

print(result)