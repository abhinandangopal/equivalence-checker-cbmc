int binary_search(int a[], int n, int key)
{
  int lo = 0;
  int hi = n - 1;
  while (lo <= hi)
  {
    int mid = lo + ((hi - lo) / 2);
    if (!(a[mid] == key))
    {
    }
    else
      return mid;
    if (!(a[mid] < key))
      hi = mid - 1;
    else
      lo = mid + 1;
  }

  return -1;
}


