int binary_search(int a[], int n, int key)
{
  int lo = 0;
  int hi = n - 1;
  while (hi >= lo)
  {
    int mid = ((hi - lo) / 2) + lo;
    if (key == a[mid])
      return mid;
    if (key > a[mid])
      lo = 1 + mid;
    else
      hi = mid - 1;
  }

  return -1;
}


