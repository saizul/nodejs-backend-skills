FROM node
WORKDIR /app
COPY . .
RUN npm install
ENV API_TOKEN=not-a-real-token-value
ADD https://example.com/tool.tar.gz /tmp/
EXPOSE 3000
CMD npm start
