time=$(shell date "+%Y%m%d")
version=1.2.1-dev-$(time)
CGO_ENABLED=1
docker-aliyun-dev: clean webapp
	@echo "Start Aliyun Dev Docker Image Build..."
	@echo "Image Version:$(version)"
	$(eval image := 47.112.3.95:5000/flowy-auth:$(version))
	@echo $(image)
	docker build  --target production -f Dockerfile-Quick -t  $(image) .
	docker push $(image)
.PHONY: clean webapp docker-aliyun-dev

clean:
	@echo "clean (noop)"

webapp:
	@echo "webapp (noop)"
