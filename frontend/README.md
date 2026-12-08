# EcomReview AI — Modern SaaS Executive Frontend

Giao diện điều hành trực quan (SPA) dành cho chủ shop và đội ngũ Marketing SME, được xây dựng bằng **React 18 + Vite 6 + Tailwind CSS + Recharts + Lucide Icons**.

Frontend kết nối trực tiếp tới máy chủ **FastAPI Backend** (qua Vite proxy `/api` tới `http://127.0.0.1:8000` hoặc biến môi trường `VITE_API_BASE_URL`).

---

## Hướng Dẫn Khởi Chạy Nhanh

### Cách 1: Click đúp file `start.bat` (Windows)
Đảm bảo máy chủ Backend FastAPI đang chạy (mặc định cổng `8000`), sau đó mở thư mục `frontend/` và chạy trực tiếp `start.bat`.

### Cách 2: Chạy bằng dòng lệnh tại thư mục `frontend/`
```powershell
npm install
npm run dev
```
Sau đó mở trình duyệt tại: **`http://localhost:5173/overview`**

### Cách 3: Đóng gói Docker từ thư mục `frontend/`
```powershell
docker build -t ecomreview-frontend .
docker run -p 5173:80 ecomreview-frontend
```

<!-- CreBy: MenBoyBMN -->
