FROM mcr.microsoft.com/playwright:v1.65.2-noble@sha256:d25b33f3d4d72b7cdc149823ebe8ced8df5d9cd2ceb543cfc92e1bfac071d2e5
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libheif-examples libheif-plugin-x265 && rm -rf /var/lib/apt/lists/*
WORKDIR /tests
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN ./make-demo-clip /tests/demo.mp4
RUN ./make-phone-fixtures /tests/phone
CMD ["npm", "exec", "--offline", "--", "playwright", "test", "--grep", "@smoke"]
