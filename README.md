# AI Trading Desk - BTC/USD Simülasyonu

Yalnızca sanal/paper işlem içindir. Gerçek emir gönderme veya borsa kimlik bilgisi içermez.

- `bot.py`: Coinbase public BTC-USD saatlik mumlarıyla simülasyon.
- `requirements.txt`: Python kütüphaneleri.
- `state/virtual_wallet.json`: 250 USD başlangıçlı sanal cüzdan.
- `state/trade_history.csv`: işlem geçmişi.
- `.github/workflows/bot.yml`: saatlik GitHub Actions görevi.

Notlar:
- GitHub zamanlanmış görevleri gecikebilir veya atlanabilir; bu 7/24 sunucu garantisi değildir.
- Coinbase'ten son 300 saatlik mum alınır. Kayıtlı mum bu pencerenin çok gerisinde kalırsa bot eksik mumları atlamamak için hata verir.
- Stratejinin kârlı olduğu kanıtlanmamıştır. Yalnızca ileriye dönük simülasyon içindir.
